"""The second brain (DESIGN 19.1, NORMATIVE interface).

    from contextbridge.brain import Brain
    b = Brain.open("brains/mira", room_mode=True, backend="mock")   # room: read-only, private chunks excluded
    b.search("answer engines", k=5); b.ask("What has she built?"); b.get("br:notes:1a2b3c4d")
    b.card_for_task("find a teammate for a GEO hackathon project", "teammate_match")

Code, not the model, decides in `ask`: a quote survives only if it is a verbatim span of the text behind its ref
(after whitespace normalisation) and the ref was retrieved for this question; no surviving evidence -> unknown.
`confidence` is computed from the surviving evidence (formula in `confidence_of`), never taken from the model.

`ask(question, goal=...)`: a room's goal (text written by another party) is context only. It adds a few retrieved
excerpts (GOAL_ROWS) and is shown to the model as data so a question like "what is relevant to the goal of this
room?" has something to search with. It is never an instruction and never evidence: evidence is still a verbatim
quote of a retrieved excerpt of the owner's own data.
"""
from __future__ import annotations

from pathlib import Path

from ..backends import get_backend, make_prompt
from ..injection import scan
from . import llm  # noqa: F401  (registers the mock tasks brain_answer / brain_card)
from .store import (DB_NAME, INTERFACE, KINDS, MANIFEST_NAME, SCHEMA_VERSION, TASKCARD_VERSION, BrainError, Doc,
                    ReadOnlyBrain, Store, default_brain_dir)
from .text import first_sentences, norm_ws, query_terms

__all__ = ["Brain", "BrainError", "ReadOnlyBrain", "Doc", "SCHEMA_VERSION", "TASKCARD_VERSION", "INTERFACE",
           "default_brain_dir", "confidence_of", "MAX_QUESTION_CHARS", "MAX_ANSWER_CHARS", "MAX_QUOTE_CHARS"]

MAX_QUESTION_CHARS = 2000
MAX_GOAL_CHARS = 2000
MAX_ANSWER_CHARS = 4000       # the room contract's answer limit
MAX_QUOTE_CHARS = 300
MIN_QUOTE_CHARS = 12
MAX_EVIDENCE = 4
CHUNK_CHARS_IN_PROMPT = 1500
CARD_MAX_ITEMS = 12
GOAL_ROWS = 4                 # extra excerpts retrieved by the room goal, after the question's own
UNKNOWN_ANSWER = "The owner's data does not show this."
TEMPLATES = ("teammate_match", "shortlist", "service_fit", "open")
TEMPLATE_QUERIES = {
    "teammate_match": ["built shipped project prototype", "skills tools experience",
                       "looking for team collaborators partner", "can help offer"],
    "shortlist": ["built shipped project experience", "skills tools", "available time commitment"],
    "service_fit": ["problem need looking for", "current goals plans", "budget timeline"],
    "open": [],
}

KIND_BASE = {"built": 0.75, "wrote": 0.60, "note": 0.45, "asked": 0.35}
KIND_ORDER = {"built": 0, "wrote": 1, "note": 2, "asked": 3}


def confidence_of(kinds: list[str], sources: list[str], self_reported: list[bool]) -> float:
    """base by the strongest kind (built 0.75 > wrote 0.60 > note 0.45 > asked 0.35); +0.05 per further piece of
    evidence (at most +0.15); +0.05 when the evidence comes from 2+ sources; at most 0.60 when every piece is
    self-reported (interview, memory export); at most 0.95. No evidence -> 0.0."""
    if not kinds:
        return 0.0
    strongest = min(kinds, key=lambda k: KIND_ORDER.get(k, 9))
    c = KIND_BASE.get(strongest, 0.35) + min(0.15, 0.05 * (len(kinds) - 1))
    if len(set(sources)) >= 2:
        c += 0.05
    if self_reported and all(self_reported):
        c = min(c, 0.60)
    return round(min(c, 0.95), 2)


def _clip(s, n: int) -> str:
    s = s if isinstance(s, str) else ""
    return s if len(s) <= n else s[:n - 1].rstrip() + "…"


class Brain(Store):
    @classmethod
    def open(cls, path, *, read_only: bool = False, room_mode: bool = False, backend=None) -> "Brain":
        p = Path(path).expanduser()
        if not (p / MANIFEST_NAME).is_file():
            raise BrainError(f"no brain at {p} (missing {MANIFEST_NAME}; run `cb brain init`)")
        ro = bool(read_only or room_mode)
        b = cls(p, cls._connect(p / DB_NAME, ro), read_only=ro, room_mode=bool(room_mode))
        b.backend = cls._resolve_backend(backend)
        return b

    @classmethod
    def init(cls, path, owner_id: str, kind: str, display_name: str, backend=None) -> "Brain":
        p = cls.create(path, owner_id, kind, display_name)
        return cls.open(p, backend=backend)

    @staticmethod
    def _resolve_backend(backend):
        if backend is None:
            return get_backend("mock")
        if isinstance(backend, str):
            return get_backend(backend)
        return backend

    def _owner_ctx(self) -> dict:
        o = self.owner
        return {"kind": o.get("kind"), "display_name": o.get("display_name")}

    # ------------------------------------------------------------ ask

    MAX_ROUTED = 4

    def _interview_rows(self, question: str) -> list:
        """The owner's own interview answers to the interview question(s) of the question's primary intent
        (text.primary_interview_ids), visible chunks only (room mode: private excluded by the same clause as search),
        never the 'must never be shared' answer. A mediator's interview-style question rarely shares words with
        the answer, so word search alone misses it (F5 finding)."""
        from .interview import NEVER_SHARE_ID, SOURCE
        from .text import primary_interview_ids
        ids = [i for i in primary_interview_ids(question) if i != NEVER_SHARE_ID]
        if not ids:
            return []
        order = " ".join(f"WHEN ? THEN {n}" for n in range(len(ids)))
        sql = (f"SELECT c.ref, c.title, c.kind, c.source, c.doc, c.date, c.locator, c.text FROM chunks c "
               f"WHERE c.source=? AND c.doc IN ({','.join('?' * len(ids))}) AND {self._vis('c')} "
               f"ORDER BY CASE c.doc {order} END, c.seq LIMIT ?")
        with self._lock:
            return self.conn.execute(sql, (SOURCE, *ids, *ids, self.MAX_ROUTED)).fetchall()

    def ask(self, question: str, *, k: int = 8, goal: str | None = None) -> dict:
        """Answer one question from the owner's data. `goal` (optional): the room's goal, context only (see the
        module docstring): it adds up to GOAL_ROWS retrieved excerpts and is passed to the model as data."""
        if not isinstance(question, str) or not question.strip():
            raise ValueError("question must be a non-empty string")
        if len(question) > MAX_QUESTION_CHARS:
            raise ValueError(f"question longer than {MAX_QUESTION_CHARS} characters")
        goal = _clip(goal.strip(), MAX_GOAL_CHARS) if isinstance(goal, str) and goal.strip() else None
        k = max(1, min(int(k), 20))
        flags = sorted({h["kind"] for h in scan(question)})
        routed = self._interview_rows(question)
        rows, seen = [], set()
        for r in [*routed, *self._search_rows(question, k)]:   # the owner's matching interview answer first
            if r["ref"] not in seen and len(rows) < k:
                seen.add(r["ref"])
                rows.append(r)
        by_goal = []
        if goal:                                               # then a few excerpts that match the room's goal
            for r in self._search_rows(goal, k):
                if r["ref"] not in seen and len(by_goal) < GOAL_ROWS:
                    seen.add(r["ref"])
                    by_goal.append(r)
            rows.extend(by_goal)
        engine = getattr(self.backend, "name", "unknown")
        model = getattr(self.backend, "model", None)
        basis = {"engine": engine, "model": model, "retrieved": [r["ref"] for r in rows],
                 "routed": [r["ref"] for r in routed], "flags": flags, "model_called": False, "dropped_evidence": 0}
        if goal:
            basis["goal_given"] = True
            basis["goal_retrieved"] = [r["ref"] for r in by_goal]
            basis["goal_flags"] = sorted({h["kind"] for h in scan(goal)})
        if not rows:
            return {"answer": UNKNOWN_ANSWER, "evidence": [], "confidence": 0.0, "unknown": True, "basis": basis}
        chunks = [{"ref": r["ref"], "title": r["title"], "kind": r["kind"], "source": r["source"], "date": r["date"],
                   "text": r["text"][:CHUNK_CHARS_IN_PROMPT]} for r in rows]
        ctx = {"task": "brain_answer", "question": question, "owner": self._owner_ctx(), "chunks": chunks,
               "limits": {"answer_chars": MAX_ANSWER_CHARS, "quote_chars": MAX_QUOTE_CHARS}}
        if goal:
            ctx["room_goal"] = goal       # data written by another party: context for the question, never evidence
        res = self.backend.complete(system=llm.ASK_SYSTEM, prompt=make_prompt(ctx, llm.ASK_INSTRUCTIONS),
                                    purpose="brain_ask", json_mode=True)
        basis["model_called"] = True
        data = res.data if (res.ok and isinstance(res.data, dict)) else {}
        if not res.ok:
            basis["error"] = _clip(res.error or "model call failed", 200)
        # ---- code decides: verbatim quotes of retrieved refs only
        texts = {r["ref"]: norm_ws(r["text"]) for r in rows}
        by_ref = {r["ref"]: r for r in rows}
        sr = self._self_reported_sources()
        evidence, dropped = [], 0
        raw_ev = data.get("evidence") if isinstance(data.get("evidence"), list) else []
        for ev in raw_ev[:20]:
            ref = ev.get("ref") if isinstance(ev, dict) else None
            quote = norm_ws(ev.get("quote")) if isinstance(ev, dict) and isinstance(ev.get("quote"), str) else ""
            quote = quote[:MAX_QUOTE_CHARS].strip()
            ok = (isinstance(ref, str) and ref in texts and len(quote) >= MIN_QUOTE_CHARS and quote in texts[ref]
                  and not any(e["ref"] == ref and e["quote"] == quote for e in evidence))
            if ok and len(evidence) < MAX_EVIDENCE:
                evidence.append({"ref": ref, "quote": quote})
            elif not ok:
                dropped += 1
        basis["dropped_evidence"] = dropped
        model_unknown = data.get("unknown") is True
        if not evidence:
            return {"answer": UNKNOWN_ANSWER, "evidence": [], "confidence": 0.0, "unknown": True, "basis": basis}
        answer = data.get("answer") if isinstance(data.get("answer"), str) else ""
        answer = _clip(answer.strip(), MAX_ANSWER_CHARS) or " ".join(e["quote"] for e in evidence)[:MAX_ANSWER_CHARS]
        kinds = [by_ref[e["ref"]]["kind"] for e in evidence]
        srcs = [by_ref[e["ref"]]["source"] for e in evidence]
        conf = confidence_of(kinds, srcs, [s in sr for s in srcs])
        if model_unknown:
            conf = round(conf * 0.5, 2)
        return {"answer": answer, "evidence": evidence, "confidence": conf, "unknown": model_unknown,
                "basis": basis}

    # ------------------------------------------------------------ card_for_task

    def _goal_parts(self, goal: str) -> list[str]:
        import re
        parts = re.split(r"[,;:.!?\n]+|\s+(?:and|und|и|or|oder|или)\s+", goal)
        return [p.strip() for p in parts if query_terms(p)]

    def _part_covered(self, part: str) -> bool:
        """A part of the goal is covered when at least half of its content terms (rounded up) hit the brain."""
        terms = query_terms(part)
        hits = sum(1 for t in terms if self._search_rows(t, 1))
        return bool(terms) and hits * 2 >= len(terms) + (len(terms) % 2)

    def card_for_task(self, goal: str, template: str = "open") -> dict:
        if not isinstance(goal, str) or not goal.strip():
            raise ValueError("goal must be a non-empty string")
        if len(goal) > MAX_GOAL_CHARS:
            raise ValueError(f"goal longer than {MAX_GOAL_CHARS} characters")
        if template not in TEMPLATES:
            template = "open"
        seen, cands = set(), []
        for q in [goal, *TEMPLATE_QUERIES[template]]:
            for r in self._search_rows(q, 16):
                if r["ref"] not in seen:
                    seen.add(r["ref"])
                    cands.append(r)
        cands = cands[:40]
        by_ref = {r["ref"]: r for r in cands}
        unknown = [f"nothing in the brain on: {_clip(p, 160)}" for p in self._goal_parts(goal)
                   if not self._part_covered(p)][:6]
        items = []
        flags = sorted({h["kind"] for h in scan(goal)})
        if cands:
            ctx = {"task": "brain_card", "goal": goal, "template": template, "owner": self._owner_ctx(),
                   "max_items": CARD_MAX_ITEMS,
                   "candidates": [{"ref": r["ref"], "doc_key": f"{r['source']}|{r['doc']}", "title": r["title"],
                                   "kind": r["kind"], "source": r["source"], "date": r["date"],
                                   "text": r["text"][:600]} for r in cands]}
            res = self.backend.complete(system=llm.CARD_SYSTEM, prompt=make_prompt(ctx, llm.CARD_INSTRUCTIONS),
                                        purpose="brain_card", json_mode=True)
            data = res.data if (res.ok and isinstance(res.data, dict)) else {}
            for it in (data.get("items") if isinstance(data.get("items"), list) else [])[:CARD_MAX_ITEMS * 2]:
                if not isinstance(it, dict):
                    continue
                refs = [r for r in (it.get("evidence") or []) if isinstance(r, str) and r in by_ref]
                refs = list(dict.fromkeys(refs))[:5]
                title = _clip(norm_ws(it.get("title")) if isinstance(it.get("title"), str) else "", 120)
                summary = _clip(norm_ws(it.get("summary")) if isinstance(it.get("summary"), str) else "", 300)
                if not refs or not title or not summary:
                    continue
                kind = min((by_ref[r]["kind"] for r in refs), key=lambda k: KIND_ORDER.get(k, 9))
                items.append({"title": title, "summary": summary, "kind": kind, "evidence": refs})
                if len(items) >= CARD_MAX_ITEMS:
                    break
            for u in (data.get("unknown") if isinstance(data.get("unknown"), list) else [])[:6]:
                if isinstance(u, str) and u.strip() and len(unknown) < 8:
                    unknown.append(_clip(norm_ws(u), 160))
        if not items and not unknown:
            unknown.append(f"nothing in the brain on: {_clip(goal, 160)}")
        o = self.owner
        from .store import _now
        return {"schema_version": TASKCARD_VERSION,
                "owner": {"id": o.get("id"), "kind": o.get("kind"), "display_name": o.get("display_name")},
                "goal": goal, "template": template, "generated_at": _now(), "items": items, "unknown": unknown,
                "basis": {"engine": getattr(self.backend, "name", "unknown"), "candidates": len(cands),
                          "flags": flags}}
