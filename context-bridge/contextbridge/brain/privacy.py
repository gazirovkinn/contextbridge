"""The privacy pass of the brain: two modes, special categories private by default, the owner's releases.

Marks the pass owns (it recomputes them from scratch on every run, so a refresh never duplicates anything):
- `special_category:<kind>[,<kind>]` on a chunk the detector flags, in both modes (F6: the same combined check as the
  cards, `contextbridge.evidence.sensitive_categories` = `sensitive.classify` plus the evidence patterns: family, legal
  status, credentials, third-party names and contacts; 15 of the 16 probe phrases instead of 14)
  (GDPR art. 9 wants an explicit act of the owner for these; the release is one command away);
- `pending_review` on every chunk of a source the owner did not write for this purpose (chat exports, notes, Drive,
  fixtures), in mode `careful` only. Interview answers, the memory-export answer, the company brain file and the
  owner's own public website pages (cb brain snapshot) are askable at once.

FIX1 (round-3 evaluation, findings 1, 2 and 4):
- the pass runs INSIDE every ingest transaction (`Store.ingest` -> `sync`), so a chunk is never committed, and never
  visible to a room reader, before it is classified; an aborted build leaves only classified chunks behind;
- every route sets a mode before its first ingest: `cb brain build`, `cb brain init` (+ `ingest`/`interview`) and the
  build-mode MCP tools; a brain without a stored mode gets `DEFAULT_MODE` = `careful` on its first write through
  these routes (a brain written only through the library API with no mode gets the special-category marks, which
  both modes share);
- a special-category hit on one chunk marks every chunk of the same document (note, chat, Drive file).

Marks the owner set (a `private/` folder, `cb_access: private`, the never-share interview answer, `cb brain private`)
are never touched here. A release is an explicit command of the owner on this machine (`cb brain review --release...`):
it is stored in the table `releases` and logged in `brain.json` (`releases`); no MCP tool and no room can call it.
"""
from __future__ import annotations

import json
from collections import Counter
from datetime import datetime, timezone

from ..evidence import SENSITIVE_PATTERNS, sensitive_categories
from ..sensitive import CATEGORIES as _SPECIAL_CATEGORIES
from .store import MANIFEST_NAME, BrainError, visible_clause
from .text import REF_RE, safe_source_name

MODES = ("all", "careful")
DEFAULT_MODE = "careful"          # FIX1 point 2: no mode given -> careful
SPECIAL = "special_category:"
PENDING = "pending_review"
OWNER_WRITTEN_TYPES = ("interview", "memory_export", "company_file")
# pages the owner itself published on its public website (cb brain snapshot --site): askable at once in mode careful,
# because the owner already showed them to everyone; the special-category check still runs on them
PUBLISHED_TYPES = ("website",)
RELEASE_LOG_MAX = 50
CATEGORIES = tuple(sorted(set(_SPECIAL_CATEGORIES) | set(SENSITIVE_PATTERNS)))   # every name the pass can write


def categories_of(text: str) -> list[str]:
    """The brain's detector: the cards' combined check (one number for the project: 15 of 16 probe phrases)."""
    return sensitive_categories(text or "")

_TABLE = ("CREATE TABLE IF NOT EXISTS releases(kind TEXT NOT NULL, source TEXT NOT NULL, target TEXT NOT NULL, "
          "at TEXT, PRIMARY KEY(kind, source, target))")


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def is_auto(reason: str | None) -> bool:
    return bool(reason) and (reason.startswith(SPECIAL) or reason == PENDING)


def mode_of(b) -> str | None:
    return b._file_manifest().get("privacy_mode")


def _releases(b) -> set[tuple[str, str, str]]:
    try:
        return {(r[0], r[1], r[2]) for r in b.conn.execute("SELECT kind, source, target FROM releases")}
    except Exception:   # an older brain opened read-only has no table yet
        return set()


def _set_manifest(b, **fields) -> None:
    p = b.path / MANIFEST_NAME
    man = json.loads(p.read_text("utf-8"))
    new = {**man, **fields}
    if new != man:
        p.write_text(json.dumps(new, ensure_ascii=False, indent=2) + "\n", "utf-8")


def desired_marks(b, mode: str | None, source: str | None = None) -> dict[tuple[str, str, str], str]:
    """{(scope 'ref', source, ref): reason} the pass wants, given the mode and the owner's releases.
    `mode` None = special categories only (a library brain with no mode). `source` limits the pass to one source.
    A special-category hit on one chunk marks every chunk of its document: the union of the categories of the
    document's chunks that are not released (FIX1 point 6)."""
    rel = _releases(b)
    pending_all = ("pending", "*", "*") in rel
    types = {r[0]: r[1] for r in b.conn.execute("SELECT name, type FROM sources")}
    sql = "SELECT ref, source, doc, title, text FROM chunks"
    rows = b.conn.execute(sql + (" WHERE source=? ORDER BY ref" if source else " ORDER BY ref"),
                          (source,) if source else ()).fetchall()
    per_chunk: dict[str, list[str]] = {}
    per_doc: dict[tuple[str, str], set[str]] = {}
    for r in rows:
        if ("ref", r["source"], r["ref"]) in rel:
            continue
        cats = categories_of((r["title"] or "") + "\n" + r["text"])
        cats = [c for c in cats if ("category", "*", c) not in rel]
        per_chunk[r["ref"]] = cats
        if cats:
            per_doc.setdefault((r["source"], r["doc"]), set()).update(cats)
    out: dict[tuple[str, str, str], str] = {}
    for r in rows:
        ref, src, doc = r["ref"], r["source"], r["doc"]
        if ref not in per_chunk:          # released by the owner
            continue
        doc_cats = per_doc.get((src, doc))
        if doc_cats:
            out[("ref", src, ref)] = SPECIAL + ",".join(sorted(doc_cats))
            continue
        if mode == "careful" and not pending_all and types.get(src) not in OWNER_WRITTEN_TYPES + PUBLISHED_TYPES:
            released = any(k == "pending" and s == src and (t == "*" or doc.startswith(t)) for k, s, t in rel)
            if not released:
                out[("ref", src, ref)] = PENDING
    return out


def sync(b, mode: str | None, source: str | None = None) -> tuple[int, int]:
    """Bring the automatic marks (of one source, or of all) in line with `desired_marks`. Runs inside the CALLER's
    transaction (no commit here) -> (added, removed). The owner's own marks are never touched."""
    want = desired_marks(b, mode, source)
    q = "SELECT * FROM marks" + (" WHERE source=?" if source else "")
    have = {(r["scope"], r["source"], r["target"]): r["reason"]
            for r in b.conn.execute(q, (source,) if source else ())}
    added = removed = 0
    for key, reason in have.items():
        if is_auto(reason) and want.get(key) != reason:
            b.conn.execute("DELETE FROM marks WHERE scope=? AND source=? AND target=?", key)
            removed += 1
    for key, reason in want.items():
        if key not in have or (is_auto(have[key]) and have[key] != reason):
            added += b.conn.execute("INSERT OR IGNORE INTO marks VALUES (?,?,?,?)", (*key, reason)).rowcount
    return added, removed


def apply(b, mode: str | None = None) -> dict:
    """Run the pass over the whole brain (write mode) in one transaction. `mode` None = the stored mode, else
    DEFAULT_MODE (careful): there is no route that leaves a brain without a mode any more."""
    b._need_write()
    mode = mode or mode_of(b) or DEFAULT_MODE
    if mode not in MODES:
        raise ValueError(f"mode must be one of {MODES}")
    with b._lock, b.conn:
        b.conn.execute(_TABLE)
    if mode_of(b) != mode:
        _set_manifest(b, privacy_mode=mode)      # before the marks: an ingest that follows classifies with it
    with b._lock, b.conn:
        added, removed = sync(b, mode)
        if added or removed:
            b._rebuild_room_index()
    b._write_manifest(touched=bool(added or removed))
    return {"mode": mode, "changed": bool(added or removed), "marks_added": added, "marks_removed": removed}


def ensure_mode(b, mode: str | None = None) -> dict:
    """Before the first write of a step-by-step route: set `mode` (or keep the stored one, else DEFAULT_MODE) and
    classify what is already there."""
    return apply(b, mode or mode_of(b) or DEFAULT_MODE)


def refresh(b) -> dict:
    """After an ingest or an interview answer: re-run the pass with the stored mode (DEFAULT_MODE if none)."""
    return apply(b)


# ------------------------------------------------------------------ inventory (what is private and why)

def _chunk_reasons(b) -> list[dict]:
    marks = [dict(r) for r in b.conn.execute("SELECT * FROM marks")]
    out = []
    for r in b.conn.execute("SELECT ref, source, doc, title FROM chunks ORDER BY source, doc, seq"):
        reasons = []
        for m in marks:
            if m["source"] != r["source"]:
                continue
            if (m["scope"] == "source" or (m["scope"] == "doc" and r["doc"].startswith(m["target"]))
                    or (m["scope"] == "ref" and m["target"] == r["ref"])):
                reasons.append(m["reason"] or "owner")
        out.append({"ref": r["ref"], "source": r["source"], "doc": r["doc"], "title": r["title"], "reasons": reasons})
    return out


def group_of(reason: str) -> str:
    if reason.startswith(SPECIAL):
        return "special"
    if reason == PENDING:
        return "pending"
    return "owner"


def inventory(b) -> dict:
    """Counts and per-document list of what is private and why (titles and counts, no text)."""
    rows = _chunk_reasons(b)
    cats: Counter = Counter()
    groups: Counter = Counter()
    docs: dict[tuple[str, str], dict] = {}
    for r in rows:
        d = docs.setdefault((r["source"], r["doc"]), {"source": r["source"], "doc": r["doc"], "title": r["title"],
                                                      "chunks": 0, "private": 0, "reasons": Counter(), "refs": []})
        d["chunks"] += 1
        if not r["reasons"]:
            continue
        d["private"] += 1
        gs = {group_of(x) for x in r["reasons"]}
        for g in sorted(gs):
            groups[g] += 1
        if "owner" in gs and len(gs) > 1:
            groups["auto_also_owner"] += 1
        for x in sorted(set(r["reasons"])):
            if x.startswith(SPECIAL):
                for c in x[len(SPECIAL):].split(","):
                    cats[c] += 1
                    d["reasons"][f"special:{c}"] += 1
            else:
                d["reasons"]["pending review" if x == PENDING else f"owner: {x}"] += 1
        if any(group_of(x) != "owner" for x in r["reasons"]):
            d["refs"].append(r["ref"])
    private_docs = [{**d, "reasons": dict(sorted(d["reasons"].items()))} for d in docs.values() if d["private"]]
    return {"chunks": len(rows), "private": sum(1 for r in rows if r["reasons"]),
            "by_group": {g: groups.get(g, 0) for g in ("owner", "special", "pending")},
            "auto_also_owner": groups.get("auto_also_owner", 0),
            "special_by_category": dict(sorted(cats.items())), "documents": private_docs,
            "privacy_mode": mode_of(b), "releases": b._file_manifest().get("releases", [])}


# ------------------------------------------------------------------ releases (owner's explicit commands only)

def release(b, *, source_doc: str | None = None, ref: str | None = None, category: str | None = None,
            all_pending: bool = False) -> dict:
    b._need_write()
    if sum(x is not None and x is not False for x in (source_doc, ref, category, all_pending or None)) != 1:
        raise ValueError("give exactly one of --release SOURCE[:DOC_PREFIX], --release-ref REF, "
                         "--release-category KIND, --release-all-pending")
    with b._lock, b.conn:
        b.conn.execute(_TABLE)
    if ref is not None:
        m = REF_RE.match(ref)
        if not m or not b.conn.execute("SELECT 1 FROM chunks WHERE ref=?", (ref,)).fetchone():
            raise BrainError(f"no chunk {ref!r} in this brain")
        key, what = ("ref", m.group(1), ref), f"ref {ref}"
    elif category is not None:
        if category not in CATEGORIES:
            raise ValueError(f"category must be one of {CATEGORIES}")
        key, what = ("category", "*", category), f"category {category}"
    elif all_pending:
        key, what = ("pending", "*", "*"), "all pending review"
    else:
        src, _, prefix = source_doc.partition(":")
        src = safe_source_name(src)
        if not b.conn.execute("SELECT 1 FROM sources WHERE name=?", (src,)).fetchone():
            raise BrainError(f"no source {src!r} in this brain")
        key, what = ("pending", src, prefix or "*"), f"source {src}" + (f" documents {prefix}*" if prefix else "")
    before = b.conn.execute(f"SELECT COUNT(*) FROM chunks c WHERE NOT ({visible_clause('c')})").fetchone()[0]
    with b._lock, b.conn:
        b.conn.execute("INSERT OR IGNORE INTO releases VALUES (?,?,?,?)", (*key, _now()))
    res = apply(b, mode_of(b) or "all")
    after = b.conn.execute(f"SELECT COUNT(*) FROM chunks c WHERE NOT ({visible_clause('c')})").fetchone()[0]
    entry = {"at": _now(), "release": what, "chunks_now_askable": before - after}
    log = (b._file_manifest().get("releases") or []) + [entry]
    _set_manifest(b, releases=log[-RELEASE_LOG_MAX:])
    still = []
    if key[0] == "pending":
        still.append("special categories stay private: release them with --release-category KIND or --release-ref REF")
    still.append("your own marks (private/ folder, cb_access: private, never-share answer, cb brain private) are not "
                 "touched by a release: undo one with cb brain private --undo ...")
    return {**entry, "private_chunks_now": after, "pass": res, "note": still}
