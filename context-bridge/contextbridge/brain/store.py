"""The brain store: one SQLite file with FTS5 (`brain.sqlite`) plus the manifest `brain.json` (DESIGN 19.1).

Tables
- sources(name, type, path_label, self_reported, ingested_at)
- chunks(ref, source, doc, title, kind, date, locator, text, seq, meta)      one chunk = unit of storage and evidence
- marks(scope 'source'|'doc'|'ref', source, target, reason)                privacy marks (never on derived items)
- releases(kind, source, target, at)          the owner's explicit releases of auto marks (privacy.py)
- fts_all  (FTS5 over every chunk: the owner's own view)
- fts_room (FTS5 over the chunks visible in room mode only). Room mode searches ONLY this index, so ranking
  statistics (document count, average length, term frequencies) never include a private chunk: two brains that
  differ only in a private chunk give byte-identical room results, scores included.

Read-only (`read_only=True`, implied by `room_mode=True`): the database is opened through a `mode=ro` URI and
`PRAGMA query_only=ON`; no file under the brain folder is created or modified (no journal, no WAL, no stamps).
"""
from __future__ import annotations

import json
import os
import sqlite3
import threading
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import quote

from .text import REF_RE, fts_query, make_ref, safe_source_name

SCHEMA_VERSION = "cb.brain/0.1"
TASKCARD_VERSION = "cb.taskcard/0.1"
DB_NAME = "brain.sqlite"
MANIFEST_NAME = "brain.json"
INTERFACE = ["search", "ask", "get", "card_for_task"]
KINDS = ("built", "wrote", "asked", "note")
OWNER_KINDS = ("person", "company")

_SCHEMA = """
CREATE TABLE IF NOT EXISTS sources(name TEXT PRIMARY KEY, type TEXT NOT NULL, path_label TEXT,
    self_reported INTEGER NOT NULL DEFAULT 0, ingested_at TEXT);
CREATE TABLE IF NOT EXISTS chunks(ref TEXT PRIMARY KEY, source TEXT NOT NULL, doc TEXT NOT NULL, title TEXT,
    kind TEXT NOT NULL, date TEXT, locator TEXT, text TEXT NOT NULL, seq INTEGER, meta TEXT);
CREATE INDEX IF NOT EXISTS chunks_by_doc ON chunks(source, doc);
CREATE TABLE IF NOT EXISTS marks(scope TEXT NOT NULL, source TEXT NOT NULL, target TEXT NOT NULL, reason TEXT,
    PRIMARY KEY(scope, source, target));
CREATE TABLE IF NOT EXISTS releases(kind TEXT NOT NULL, source TEXT NOT NULL, target TEXT NOT NULL, at TEXT,
    PRIMARY KEY(kind, source, target));
CREATE VIRTUAL TABLE IF NOT EXISTS fts_all USING fts5(ref UNINDEXED, title, text,
    tokenize='unicode61 remove_diacritics 2');
CREATE VIRTUAL TABLE IF NOT EXISTS fts_room USING fts5(ref UNINDEXED, title, text,
    tokenize='unicode61 remove_diacritics 2');
"""


class BrainError(RuntimeError):
    pass


class ReadOnlyBrain(BrainError):
    pass


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def default_brain_dir(owner_id: str) -> Path:
    return Path.home() / "ContextBridge" / "brain" / owner_id


@dataclass
class Doc:
    """One document of a source, already cut into chunks: [(locator, title, text)]."""
    doc: str
    title: str
    kind: str
    date: str | None
    chunks: list[tuple[str, str, str]]
    private_reason: str | None = None
    meta: dict = field(default_factory=dict)


def visible_clause(alias: str = "c") -> str:
    """SQL condition: the chunk carries no privacy mark (on its source, its document prefix or itself)."""
    return (f"NOT EXISTS (SELECT 1 FROM marks m WHERE (m.scope='source' AND m.source={alias}.source) "
            f"OR (m.scope='doc' AND m.source={alias}.source AND substr({alias}.doc, 1, length(m.target))=m.target) "
            f"OR (m.scope='ref' AND m.target={alias}.ref))")


class Store:
    """Storage layer. `Brain` (in __init__) adds ask / card_for_task on top."""

    # hooks the planted-leak test replaces; production code never changes them
    _room_index = "fts_room"

    def __init__(self, path: Path, conn: sqlite3.Connection, *, read_only: bool, room_mode: bool):
        self.path = path
        self.conn = conn
        self.read_only = read_only
        self.room_mode = room_mode
        self._lock = threading.RLock()

    # ------------------------------------------------------------ open / init

    @staticmethod
    def _connect(db: Path, read_only: bool) -> sqlite3.Connection:
        if read_only:
            if not db.is_file():
                raise BrainError(f"no brain database at {db}")
            conn = sqlite3.connect(f"file:{quote(str(db.resolve()))}?mode=ro", uri=True, check_same_thread=False)
            conn.execute("PRAGMA query_only=ON")
        else:
            conn = sqlite3.connect(str(db), check_same_thread=False)
            conn.execute("PRAGMA journal_mode=DELETE")
        conn.row_factory = sqlite3.Row
        return conn

    @classmethod
    def create(cls, path, owner_id: str, kind: str, display_name: str) -> Path:
        """Create an empty brain folder (idempotent for the same owner)."""
        if kind not in OWNER_KINDS:
            raise ValueError(f"kind must be one of {OWNER_KINDS}")
        p = Path(path).expanduser()
        p.mkdir(parents=True, exist_ok=True)
        try:
            os.chmod(p, 0o700)
        except OSError:
            pass
        man_path = p / MANIFEST_NAME
        if man_path.exists():
            man = json.loads(man_path.read_text("utf-8"))
            if man.get("owner", {}).get("id") != owner_id:
                raise BrainError(f"{p} already holds the brain of {man.get('owner', {}).get('id')!r}")
        conn = cls._connect(p / DB_NAME, False)
        with conn:
            conn.executescript(_SCHEMA)
        conn.close()
        if not man_path.exists():
            man = {"schema_version": SCHEMA_VERSION,
                   "owner": {"id": owner_id, "kind": kind, "display_name": display_name},
                   "created_at": _now(), "built_at": None, "sources": [], "counts": {},
                   "interface": INTERFACE, "storage": {"engine": "sqlite-fts5", "file": DB_NAME}}
            man_path.write_text(json.dumps(man, ensure_ascii=False, indent=2) + "\n", "utf-8")
            try:
                os.chmod(man_path, 0o600)
                os.chmod(p / DB_NAME, 0o600)
            except OSError:
                pass
        return p

    # ------------------------------------------------------------ helpers

    def _need_write(self):
        if self.read_only:
            raise ReadOnlyBrain("this brain is open read-only")

    def _file_manifest(self) -> dict:
        return json.loads((self.path / MANIFEST_NAME).read_text("utf-8"))

    @property
    def owner(self) -> dict:
        return dict(self._file_manifest().get("owner") or {})

    def _vis(self, alias: str = "c") -> str:
        return visible_clause(alias) if self.room_mode else "1=1"

    def _index(self) -> str:
        return self._room_index if self.room_mode else "fts_all"

    # ------------------------------------------------------------ manifest

    def compute_manifest(self) -> dict:
        base = self._file_manifest()
        vis = self._vis("c")
        with self._lock:
            src_rows = self.conn.execute("SELECT * FROM sources ORDER BY name").fetchall()
            sources = []
            tot_docs = tot_chunks = tot_priv = 0
            for s in src_rows:
                r = self.conn.execute(
                    f"SELECT COUNT(DISTINCT c.doc) d, COUNT(*) n, MIN(c.date) f, MAX(c.date) l FROM chunks c "
                    f"WHERE c.source=? AND {vis}", (s["name"],)).fetchone()
                priv = self.conn.execute(
                    f"SELECT COUNT(*) FROM chunks c WHERE c.source=? AND NOT ({visible_clause('c')})",
                    (s["name"],)).fetchone()[0]
                if self.room_mode and r["n"] == 0:
                    continue
                entry = {"name": s["name"], "kind": s["type"], "path_label": s["path_label"],
                         "documents": r["d"], "chunks": r["n"], "first_date": r["f"], "last_date": r["l"],
                         "self_reported": bool(s["self_reported"])}
                if not self.room_mode:
                    entry["private_chunks"] = priv
                    entry["private"] = bool(self.conn.execute(
                        "SELECT 1 FROM marks WHERE scope='source' AND source=?", (s["name"],)).fetchone())
                sources.append(entry)
                tot_docs += r["d"]
                tot_chunks += r["n"]
                tot_priv += priv
        counts = {"sources": len(sources), "documents": tot_docs, "chunks": tot_chunks}
        if not self.room_mode:
            counts["private_chunks"] = tot_priv
        out = {"schema_version": SCHEMA_VERSION, "owner": base.get("owner"), "created_at": base.get("created_at"),
               "built_at": base.get("built_at"), "sources": sources, "counts": counts, "interface": INTERFACE,
               "storage": base.get("storage") or {"engine": "sqlite-fts5", "file": DB_NAME}}
        if self.room_mode:
            out["view"] = "room"
        else:
            for key in ("privacy_mode", "releases"):   # set by the privacy pass / the owner's releases (privacy.py)
                if key in base:
                    out[key] = base[key]
        return out

    @property
    def manifest(self) -> dict:
        return self.compute_manifest()

    def _write_manifest(self, touched: bool) -> None:
        if self.read_only or self.room_mode:
            return
        base = self._file_manifest()
        new = self.compute_manifest()
        if touched or not base.get("built_at"):
            new["built_at"] = _now()
        else:
            new["built_at"] = base.get("built_at")
        if new != base:
            (self.path / MANIFEST_NAME).write_text(json.dumps(new, ensure_ascii=False, indent=2) + "\n", "utf-8")

    # ------------------------------------------------------------ build mode

    def ingest(self, source: str, source_type: str, path_label: str, docs: list[Doc],
               self_reported: bool = False) -> dict:
        """Replace the chunks of `source` with `docs`. Deterministic refs: re-ingesting the same input changes
        nothing (no row and no file is rewritten)."""
        self._need_write()
        source = safe_source_name(source)
        rows: list[tuple] = []
        seen: set[str] = set()
        auto_marks: list[tuple[str, str]] = []
        for d in docs:
            if d.kind not in KINDS:
                raise ValueError(f"unknown kind {d.kind!r}")
            if d.private_reason:
                auto_marks.append((d.doc, d.private_reason))
            for seq, (loc, title, text) in enumerate(d.chunks):
                if not text or not text.strip():
                    continue
                salt, ref = 0, make_ref(source, d.doc, loc, text)
                while ref in seen:
                    salt += 1
                    ref = make_ref(source, d.doc, loc, text, salt)
                seen.add(ref)
                rows.append((ref, source, d.doc, title[:300], d.kind, d.date, loc, text, seq,
                             json.dumps(d.meta, ensure_ascii=False, sort_keys=True)))
        with self._lock:
            existing = {r[0] for r in self.conn.execute("SELECT ref FROM chunks WHERE source=?", (source,))}
            src = self.conn.execute("SELECT * FROM sources WHERE name=?", (source,)).fetchone()
            new_refs = {r[0] for r in rows}
            removed = existing - new_refs
            added = [r for r in rows if r[0] not in existing]
            marks_before = [tuple(r) for r in self.conn.execute("SELECT source, scope, target, reason FROM marks ORDER BY 1, 2, 3")]
            src_changed = (src is None or src["type"] != source_type or src["path_label"] != path_label
                           or bool(src["self_reported"]) != bool(self_reported))
            changed = bool(removed or added or src_changed)
            with self.conn:
                if src_changed:
                    self.conn.execute("INSERT OR REPLACE INTO sources VALUES (?,?,?,?,?)",
                                      (source, source_type, path_label, int(self_reported), _now()))
                for ref in sorted(removed):
                    self.conn.execute("DELETE FROM chunks WHERE ref=?", (ref,))
                    self.conn.execute("DELETE FROM fts_all WHERE ref=?", (ref,))
                for r in added:
                    self.conn.execute("INSERT INTO chunks VALUES (?,?,?,?,?,?,?,?,?,?)", r)
                    self.conn.execute("INSERT INTO fts_all(ref, title, text) VALUES (?,?,?)", (r[0], r[3], r[7]))
                for doc, reason in auto_marks:
                    self.conn.execute("INSERT OR IGNORE INTO marks VALUES ('doc', ?, ?, ?)", (source, doc, reason))
                # FIX1 point 1: classify in the SAME transaction, before the room index is rebuilt, so that no
                # reader ever sees a chunk the privacy pass has not classified (an aborted build included)
                from . import privacy as _pv
                _pv.sync(self, _pv.mode_of(self), source)
                marks_after = [tuple(r) for r in self.conn.execute("SELECT source, scope, target, reason FROM marks ORDER BY 1, 2, 3")]
                if changed or marks_after != marks_before:
                    self._rebuild_room_index()
        if changed or marks_after != marks_before:
            self._write_manifest(touched=True)
        priv = len({d for d, _ in auto_marks})
        return {"source": source, "type": source_type, "documents": len({d.doc for d in docs}),
                "chunks": len(rows), "added": len(added), "removed": len(removed), "unchanged": not changed,
                "private_documents_marked": priv}

    def _rebuild_room_index(self) -> None:
        self.conn.execute("DELETE FROM fts_room")
        self.conn.execute(f"INSERT INTO fts_room(ref, title, text) SELECT c.ref, c.title, c.text FROM chunks c "
                          f"WHERE {visible_clause('c')} ORDER BY c.ref")
        self.conn.execute("INSERT INTO fts_room(fts_room) VALUES('optimize')")

    def set_private(self, *, source: str | None = None, ref: str | None = None, doc: str | None = None,
                    undo: bool = False, reason: str = "owner") -> dict:
        """Mark a source, a document (path prefix inside a source) or one chunk private, or undo the mark."""
        self._need_write()
        if sum(x is not None for x in (ref, doc)) > 1 or (ref is None and source is None):
            raise ValueError("give --source NAME, --ref REF, or --source NAME --doc PREFIX")
        if ref is not None:
            m = REF_RE.match(ref)
            if not m:
                raise ValueError(f"not a brain ref: {ref!r}")
            key = ("ref", m.group(1), ref)
            exists = self.conn.execute("SELECT 1 FROM chunks WHERE ref=?", (ref,)).fetchone()
        elif doc is not None:
            key = ("doc", safe_source_name(source), doc)
            exists = self.conn.execute("SELECT 1 FROM chunks WHERE source=? AND substr(doc,1,?)=?",
                                       (key[1], len(doc), doc)).fetchone()
        else:
            key = ("source", safe_source_name(source), "*")
            exists = self.conn.execute("SELECT 1 FROM sources WHERE name=?", (key[1],)).fetchone()
        if not exists:
            raise BrainError(f"nothing in this brain matches {key[0]} {key[2] if key[0] != 'source' else key[1]}")
        with self._lock, self.conn:
            if undo:
                n = self.conn.execute("DELETE FROM marks WHERE scope=? AND source=? AND target=?", key).rowcount
            else:
                n = self.conn.execute("INSERT OR IGNORE INTO marks VALUES (?,?,?,?)", (*key, reason)).rowcount
            if n:
                self._rebuild_room_index()
        if n:
            self._write_manifest(touched=True)
        private_now = self.conn.execute(
            f"SELECT COUNT(*) FROM chunks c WHERE NOT ({visible_clause('c')})").fetchone()[0]
        return {"scope": key[0], "source": key[1], "target": key[2], "private": not undo, "changed": bool(n),
                "private_chunks_total": private_now}

    def marks(self) -> list[dict]:
        return [dict(r) for r in self.conn.execute("SELECT * FROM marks ORDER BY scope, source, target")]

    # ------------------------------------------------------------ queries

    def _search_rows(self, query: str, k: int) -> list[sqlite3.Row]:
        q = fts_query(query)
        if not q:
            return []
        idx = self._index()
        sql = (f"SELECT c.ref, c.title, c.kind, c.source, c.doc, c.date, c.locator, c.text, "
               f"bm25({idx}, 0.0, 2.0, 1.0) AS rank, snippet({idx}, 2, '[', ']', '…', 24) AS snip "
               f"FROM {idx} JOIN chunks c ON c.ref = {idx}.ref "
               f"WHERE {idx} MATCH ? AND {self._vis('c')} ORDER BY rank, c.ref LIMIT ?")
        with self._lock:
            try:
                return self.conn.execute(sql, (q, int(k))).fetchall()
            except sqlite3.OperationalError:
                return []

    def search(self, query: str, k: int = 8) -> list[dict]:
        if not isinstance(query, str):
            raise ValueError("query must be a string")
        k = max(1, min(int(k), 50))
        out = []
        for r in self._search_rows(query[:2000], k):
            out.append({"ref": r["ref"], "title": r["title"], "snippet": r["snip"], "kind": r["kind"],
                        "source": r["source"], "date": r["date"], "score": round(-float(r["rank"]), 4)})
        return out

    def get(self, ref: str) -> dict | None:
        if not isinstance(ref, str) or not REF_RE.match(ref):
            return None
        with self._lock:
            r = self.conn.execute(f"SELECT * FROM chunks c WHERE c.ref=? AND {self._vis('c')}", (ref,)).fetchone()
        if r is None:
            return None
        return {"ref": r["ref"], "title": r["title"], "text": r["text"], "kind": r["kind"], "source": r["source"],
                "date": r["date"], "locator": r["locator"]}

    def _self_reported_sources(self) -> set[str]:
        return {r[0] for r in self.conn.execute("SELECT name FROM sources WHERE self_reported=1")}

    def close(self) -> None:
        try:
            self.conn.close()
        except Exception:
            pass
