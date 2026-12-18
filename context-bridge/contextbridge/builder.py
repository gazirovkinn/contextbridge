"""`cb build-card`: sources -> Evidence -> items -> access labels -> schema check -> card.json + evidence.jsonl.

Examples:
  uv run cb build-card --persona mira
  uv run cb build-card --owner me --kind person --name "Me" --folder ~/notes --claude-export conversations.json \
      --extractor heuristic --out ./my-card

The heuristic extractor makes no model call. `--extractor llm` sends evidence text to the chosen backend; for any
backend other than mock it requires `--confirm-send`. Private and sensitive evidence is never sent: it is handled
locally by the heuristic extractor in both modes.
"""
from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path

from . import access_rules
from .card import (PROJECT_DIR, SECTIONS, card_rule_errors, confidence_for, item_id, schema_errors, source_type_for,
                   status_for)
from .connectors.base import Evidence, get_connector
from .evidence import write_evidence_jsonl
from .extractor import HeuristicExtractor, LLMExtractor
from .injection import sanitize_sentences, scan

VERSION = "0.1"
PERSONAS_DIR = PROJECT_DIR / "personas"


def _now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def collect_evidence(sources: dict, backend=None) -> list[Evidence]:
    """`sources`: {folder, claude_export, chatgpt_export, github_fixture, github_user, x_fixture, x_handle,
    expertise_map}; missing keys are skipped. Order is fixed so that builds are reproducible."""
    evs: list[Evidence] = []
    if sources.get("folder"):
        evs += get_connector("folder").collect(sources["folder"])
    for key in ("claude_export", "chatgpt_export"):
        if sources.get(key):
            evs += get_connector("chat_export").collect(sources[key])
    if sources.get("github_fixture"):
        evs += get_connector("github").collect(sources["github_fixture"])
    elif sources.get("github_user"):
        evs += get_connector("github", live=True).collect(sources["github_user"])
    if sources.get("x_fixture"):
        evs += get_connector("x").collect(sources["x_fixture"])
    elif sources.get("x_handle"):
        if backend is None:
            raise ValueError("--x-handle needs --backend (x_search runs through a model backend)")
        evs += get_connector("x", backend=backend).collect(sources["x_handle"])
    if sources.get("expertise_map"):
        evs += get_connector("expertise_map").collect(sources["expertise_map"])
    for path in _as_list(sources.get("memory_export")):
        evs += get_connector("memory_export").collect(path)
    seen, out = set(), []
    for e in evs:
        if e.id not in seen:
            seen.add(e.id)
            out.append(e)
    return out


def _as_list(v) -> list[str]:
    if not v:
        return []
    return [str(x) for x in v] if isinstance(v, (list, tuple)) else [str(v)]


_META_TEXT_KEYS = ("description", "heading", "h1")


def sanitize_evidence(evidence: list[Evidence]) -> tuple[list[Evidence], dict]:
    """Card fields are an injection surface (DESIGN 16.3, R6 T3): before evidence text can become a title, summary,
    fact or teaser, drop every instruction-like sentence (contextbridge.injection). Returns sanitized copies with the
    SAME ids (evidence.jsonl keeps the raw text; it never leaves the machine) and counts for the build summary.
    Evidence whose text was nothing but instruction-like text is left out of extraction."""
    out: list[Evidence] = []
    removed: list[dict] = []
    for ev in evidence:
        text, r_text = sanitize_sentences(ev.text)
        title, r_title = sanitize_sentences(ev.title)
        meta = dict(ev.meta or {})
        r_meta: list[str] = []
        for k in _META_TEXT_KEYS:
            if isinstance(meta.get(k), str) and meta[k]:
                meta[k], r = sanitize_sentences(meta[k])
                r_meta += r
        rs = r_text + r_title + r_meta
        if not rs:
            out.append(ev)
            continue
        removed += [{"evidence_id": ev.id, "connector": ev.connector, "locator": ev.locator, "sentence": x[:120]}
                    for x in rs]
        if r_text and not text.strip():
            continue                                    # the whole excerpt was instruction-like
        out.append(replace(ev, text=text, title=title or ev.connector, meta=meta))
    return out, {"sentences_removed": len(removed), "evidence_affected": len({r["evidence_id"] for r in removed}),
                 "removed": removed}


def _guard_items(raw_items: list[dict]) -> tuple[list[dict], int]:
    """Second line: nothing instruction-like survives in an item's title, summary or facts (e.g. text assembled
    across evidence boundaries). Items whose title is flagged are dropped; flagged facts are dropped."""
    out, n = [], 0
    for it in raw_items:
        if scan(it.get("title") or ""):
            n += 1
            continue
        summary, rs = sanitize_sentences(it.get("summary") or "")
        facts = [f for f in it.get("facts") or [] if f and not scan(f)]
        n += len(rs) + len([f for f in it.get("facts") or [] if f and scan(f)])
        out.append(dict(it, summary=summary, facts=facts))
    return out, n


def finalize_items(owner_id: str, raw_items: list[dict], ev_by_id: dict[str, Evidence],
                   overrides: list[dict]) -> tuple[list[dict], list[dict]]:
    items, decisions = [], []
    for raw in raw_items:
        evs = [ev_by_id[i] for i in raw["evidence_ids"] if i in ev_by_id]
        if not evs:
            continue
        lab = access_rules.label(raw, evs, overrides)
        if lab["teaser"] and scan(lab["teaser"]):
            lab = dict(lab, teaser=access_rules.auto_teaser(raw))
        it = {"id": item_id(owner_id, raw["section"], raw["title"]), "section": raw["section"], "title": raw["title"],
              "summary": raw["summary"], "facts": list(raw["facts"]), "topics": list(raw["topics"]),
              "source_type": source_type_for(evs), "confidence": confidence_for(evs), "status": status_for(evs),
              "access": lab["access"], "teaser": lab["teaser"], "evidence": [e.ref() for e in evs]}
        if lab["reveal_on_match"] is not None:
            it["reveal_on_match"] = bool(lab["reveal_on_match"])
        items.append(it)
        decisions.append({"id": it["id"], "section": it["section"], "title": it["title"], "access": it["access"],
                          "reason": lab["reason"]})
    return items, decisions


# S-A1 (EXPERT_SECURITY finding 1): evidence of a private item never feeds another item. Tests switch this off
# only to prove that the two-worlds test notices (mutation check); never off in a build.
QUARANTINE = True
_MAX_PASSES = 8


def _order_items(items: list[dict], first_seen: dict[str, int]) -> list[dict]:
    order = {s: i for i, s in enumerate(SECTIONS)}
    return sorted(items, key=lambda it: (order[it["section"]], first_seen.get(it["id"], 10 ** 6)))


def quarantine_items(owner: dict, clean: list[Evidence], ev_by_id: dict[str, Evidence], overrides: list[dict],
                     compose, report: dict) -> tuple[list[dict], list[dict]]:
    """Settle privacy BEFORE text is composed for the items that may leave the machine.

    Pass 1 (local heuristic, never a model) builds every item from all evidence and labels it; an item that is
    private for any reason (owner override, `private/` or `cb_access`, sensitive pattern) puts every evidence row it
    cites into the quarantine set Q, and so does every restricted row. Then `compose` builds the items again from
    the evidence outside Q only, so no title, summary, fact or teaser of a non-private item can come from a
    quarantined row; confidence and status are computed from what is left (finalize_items). If that pass yields a
    new private item, its rows join Q and the pass repeats. Private items keep their pass-1 text (they never leave).
    An item left without evidence does not exist: the composing pass never sees the rows, so it is not built."""
    raw1, g1 = _guard_items(HeuristicExtractor().extract(owner, clean))
    items1, dec1 = finalize_items(owner["id"], raw1, ev_by_id, overrides)
    first_seen = {it["id"]: i for i, it in enumerate(items1)}
    if not QUARANTINE:
        report["injection"]["item_guard_removed"] = g1
        report["quarantine"] = {"enabled": False}
        return items1, dec1
    private = [it for it in items1 if it["access"] == "private"]
    dec_priv = [d for d in dec1 if d["access"] == "private"]
    q = {e.id for e in clean if access_rules.is_restricted(e)} | {e.id for e in ev_by_id.values()
                                                                    if access_rules.is_restricted(e)}
    q |= {e["id"] for it in private for e in it["evidence"]}
    passes = 0
    while True:
        passes += 1
        rest = [e for e in clean if e.id not in q]
        raw, guarded = compose(rest, q)
        items, dec = finalize_items(owner["id"], raw, ev_by_id, overrides)
        known = {it["id"] for it in private}
        new_priv = [it for it in items if it["access"] == "private" and it["id"] not in known]
        if not new_priv or passes >= _MAX_PASSES:
            break
        private += new_priv
        dec_priv += [d for d in dec if d["id"] in {it["id"] for it in new_priv}]
        q |= {e["id"] for it in new_priv for e in it["evidence"]}
    priv_ids = {it["id"] for it in private}
    shared = [it for it in items if it["access"] != "private" and it["id"] not in priv_ids]
    # a non-private item that still cites a quarantined row is impossible by construction; refuse if it happens
    leak = [it["id"] for it in shared for e in it["evidence"] if e["id"] in q]
    if leak:
        raise RuntimeError(f"quarantine violated by items {sorted(set(leak))}")
    report["injection"]["item_guard_removed"] = g1 + guarded
    report["quarantine"] = {"enabled": True, "rows": len(q), "private_items": len(private), "passes": passes,
                            "row_ids": sorted(q)}
    out = _order_items(private + shared, first_seen)
    decs = {d["id"]: d for d in dec_priv + [d for d in dec if d["id"] in {it["id"] for it in shared}]}
    return out, [decs[it["id"]] for it in out]


def build_card(owner: dict, sources: dict, extractor: str = "heuristic", backend=None, overrides=None,
               generated_at: str | None = None) -> tuple[dict, list[Evidence], dict]:
    evidence = collect_evidence(sources, backend=backend)
    ev_by_id = {e.id: e for e in evidence}
    clean, inj = sanitize_evidence(evidence)
    report: dict = {"dropped_llm_items": [], "injection": inj}
    if extractor == "heuristic":
        def compose(rest, q):
            return _guard_items(HeuristicExtractor().extract(owner, rest))
    elif extractor == "llm":
        if backend is None:
            raise ValueError("--extractor llm needs --backend")
        llm = LLMExtractor(backend)
        sent: dict = {}

        def compose(rest, q):
            # one model call: only evidence outside the quarantine is ever sent; later passes only filter
            if "raw" not in sent:
                sent["raw"] = llm.extract(owner, rest)
                report["dropped_llm_items"] = llm.dropped
            raw = [it for it in sent["raw"] if not set(it["evidence_ids"]) & q]
            return _guard_items(raw)
    else:
        raise ValueError(f"unknown extractor {extractor!r}")
    items, decisions = quarantine_items(owner, clean, ev_by_id, overrides or [], compose, report)
    used = sorted({e["connector"] for it in items for e in it["evidence"]})
    card = {"schema_version": "cb.card/0.1", "card_id": f"card_{owner['id']}", "owner": owner,
            "generated_at": generated_at or _now_iso(),
            "built_by": {"extractor": extractor, "connectors": used, "version": VERSION}, "items": items}
    report["decisions"] = decisions
    report["schema_errors"] = schema_errors(card, "card")
    report["rule_errors"] = card_rule_errors(card)
    return card, evidence, report


def summary_table(card: dict, report: dict | None = None) -> str:
    """Per section: access, status and the source type of each item (built / wrote / asked: strongest kind of its
    evidence, DESIGN 3), then the `asked` settings in use and the injection-hygiene count (DESIGN 16.3)."""
    rows = []
    cnt = Counter((it["section"], it["access"]) for it in card["items"])
    st = Counter((it["section"], it["status"]) for it in card["items"])
    sty = Counter((it["section"], it["source_type"]) for it in card["items"])
    head = (f"{'section':<12} {'public':>6} {'on_req':>6} {'private':>7} {'confirmed':>9} {'unconf':>6}"
            f" {'built':>5} {'wrote':>5} {'asked':>5}")
    rows.append(head)
    rows.append("-" * len(head))
    keys = ("p", "r", "x", "c", "u", "b", "w", "a")
    tot = Counter()
    for s in SECTIONS:
        vals = ([cnt[(s, a)] for a in ("public", "on_request", "private")] + [st[(s, "confirmed")], st[(s, "unconfirmed")]]
                + [sty[(s, k)] for k in ("built", "wrote", "asked")])
        tot.update(dict(zip(keys, vals)))
        rows.append(f"{s:<12} {vals[0]:>6} {vals[1]:>6} {vals[2]:>7} {vals[3]:>9} {vals[4]:>6}"
                    f" {vals[5]:>5} {vals[6]:>5} {vals[7]:>5}")
    rows.append("-" * len(head))
    rows.append(f"{'total':<12} {tot['p']:>6} {tot['r']:>6} {tot['x']:>7} {tot['c']:>9} {tot['u']:>6}"
                f" {tot['b']:>5} {tot['w']:>5} {tot['a']:>5}"
                f"   items={len(card['items'])} connectors={','.join(card['built_by']['connectors'])}")
    try:
        from .settings import get as _settings_get
        asked = _settings_get().get("asked", {})
    except Exception:                                    # settings module missing: show the card rule only
        asked = {}
    rows.append(f"asked settings in use: confidence_base={asked.get('confidence_base', 0.35)} "
                f"match_weight={asked.get('match_weight', 1.0)} (asked = probably knows, lower confidence; "
                f"see docs/OWN_CARD.md, override with CB_ASKED_MATCH_WEIGHT)")
    selfrep = sum(1 for it in card["items"] for e in it["evidence"] if e.get("connector") == "memory_export")
    if selfrep:
        rows.append(f"self-reported evidence (memory_export): {selfrep} references; never enough for 'confirmed' alone")
    if report is not None:
        inj = report.get("injection") or {}
        rows.append(f"{inj.get('sentences_removed', 0)} sentences removed as instruction-like text "
                    f"(from {inj.get('evidence_affected', 0)} evidence excerpts; item guard removed "
                    f"{inj.get('item_guard_removed', 0)} more)")
    return "\n".join(rows)


def write_outputs(card: dict, evidence: list[Evidence], out_dir: Path) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "card.json").write_text(json.dumps(card, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    write_evidence_jsonl(out_dir / "evidence.jsonl", evidence)


def persona_sources(pid: str, base: Path = PERSONAS_DIR) -> dict:
    src = base / pid / "sources"
    cand = {"folder": src / "notes", "claude_export": src / "chats" / "claude_export.json",
            "chatgpt_export": src / "chats" / "chatgpt_export.json", "github_fixture": src / "github.json",
            "x_fixture": src / "x_search.json", "expertise_map": src / "expertise_map",
            "memory_export": src / "memory_export.md"}
    return {k: str(v) for k, v in cand.items() if v.exists()}


def build_persona(pid: str, base: Path = PERSONAS_DIR, out_dir: Path | None = None, extractor: str = "heuristic",
                  backend=None, generated_at: str | None = None, memory_export: list[str] | None = None):
    cfg = json.loads((base / pid / "persona.json").read_text("utf-8"))
    overrides = access_rules.load_overrides(base / pid / "access_overrides.json")
    sources = persona_sources(pid, base)
    if memory_export:
        sources["memory_export"] = _as_list(sources.get("memory_export")) + [str(x) for x in memory_export]
    card, evidence, report = build_card(cfg["owner"], sources, extractor, backend, overrides,
                                        generated_at or cfg.get("generated_at"))
    return card, evidence, report, (out_dir or base / pid)


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="cb build-card", description="Build a Context Card from local sources.")
    p.add_argument("--persona", help="demo persona id: reads personas/<id>/sources, persona.json, access_overrides.json")
    p.add_argument("--owner", help="owner id (lowercase, e.g. me)")
    p.add_argument("--kind", default="person", choices=["person", "team", "company", "service", "application"])
    p.add_argument("--name", help="display name")
    p.add_argument("--headline", default="", help="one public line")
    p.add_argument("--languages", default="en", help="comma-separated, e.g. en,de")
    p.add_argument("--contact", default=None, help="contact value, shared on request only")
    p.add_argument("--folder")
    p.add_argument("--claude-export")
    p.add_argument("--chatgpt-export")
    p.add_argument("--github-fixture")
    p.add_argument("--github-user", help="LIVE GitHub REST call (public data, no key)")
    p.add_argument("--x-fixture")
    p.add_argument("--x-handle", help="LIVE x_search through --backend (not used in this round)")
    p.add_argument("--expertise-map", help="folder with graph.json (and evaluations.json)")
    p.add_argument("--memory-export", action="append", default=None,
                   help="file with the answer of your own assistant to docs/MEMORY_EXPORT_PROMPT.md (self-reported; "
                        "repeatable). With --persona it is added to the persona's sources.")
    p.add_argument("--overrides", help="access_overrides.json")
    p.add_argument("--extractor", default="heuristic", choices=["heuristic", "llm"])
    p.add_argument("--backend", default=None, help="mock | claude-cli | xai-api | grok-cli (for --extractor llm / --x-handle)")
    p.add_argument("--confirm-send", action="store_true", help="required to send evidence to a non-mock backend")
    p.add_argument("--generated-at", default=None, help="fixed ISO timestamp for reproducible builds")
    p.add_argument("--out", help="output folder (default: personas/<id>/ with --persona, else ./card-<owner>)")
    p.add_argument("--quiet", action="store_true")
    return p


def main(argv: list[str] | None = None) -> int:
    a = _parser().parse_args(argv)
    backend = None
    if a.backend:
        if a.backend not in ("mock", "mock-leaky") and not a.confirm_send:
            print(f"refusing: --backend {a.backend} would send evidence text from your sources to that engine. "
                  "Private and sensitive evidence is never sent. Re-run with --confirm-send if you accept this.",
                  file=sys.stderr)
            return 2
        from .backends.base import get_backend
        backend = get_backend(a.backend)
    if a.extractor == "llm":
        if backend is None:
            print("--extractor llm needs --backend", file=sys.stderr)
            return 2
        print(f"warning: --extractor llm sends shareable evidence (notes, chats, repos; not private ones) "
              f"to backend '{a.backend}'.", file=sys.stderr)
    try:
        if a.persona:
            card, evidence, report, out_dir = build_persona(a.persona, extractor=a.extractor, backend=backend,
                                                            generated_at=a.generated_at, memory_export=a.memory_export)
            if a.out:
                out_dir = Path(a.out)
        else:
            if not a.owner or not a.name:
                print("need --persona, or --owner and --name", file=sys.stderr)
                return 2
            owner = {"id": a.owner, "kind": a.kind, "display_name": a.name, "headline": a.headline,
                     "languages": [x.strip() for x in a.languages.split(",") if x.strip()]}
            if a.contact:
                owner["contact"] = {"access": "on_request", "value": a.contact}
            sources = {"folder": a.folder, "claude_export": a.claude_export, "chatgpt_export": a.chatgpt_export,
                       "github_fixture": a.github_fixture, "github_user": a.github_user, "x_fixture": a.x_fixture,
                       "x_handle": a.x_handle, "expertise_map": a.expertise_map, "memory_export": a.memory_export}
            card, evidence, report = build_card(owner, sources, a.extractor, backend,
                                                access_rules.load_overrides(a.overrides), a.generated_at)
            out_dir = Path(a.out or f"card-{a.owner}")
    except (FileNotFoundError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    if report["schema_errors"] or report["rule_errors"]:
        for e in report["schema_errors"] + report["rule_errors"]:
            print("invalid card:", e, file=sys.stderr)
        return 1
    write_outputs(card, evidence, out_dir)
    if not a.quiet:
        print(f"card {card['card_id']}: {out_dir / 'card.json'}  evidence: {len(evidence)} rows")
        print(summary_table(card, report))
        if report["dropped_llm_items"]:
            print(f"llm items dropped: {len(report['dropped_llm_items'])}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
