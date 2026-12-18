"""A small in-test brain implementing the four methods of DESIGN 19.1 (search, ask, get, card_for_task).
Deterministic, offline, never writes. Private chunks are excluded in room_mode, as the real Brain does."""
from __future__ import annotations

import json
import re
import subprocess
import sys
from pathlib import Path

_STOP = set("a an the and or of to in on for with is are was what which who how does do your you has have would "
            "like at by from it this that".split())


def _toks(s: str) -> set[str]:
    return {w for w in re.findall(r"[a-z0-9]+", s.lower()) if w not in _STOP and len(w) > 2}


class FakeBrain:
    def __init__(self, owner: str, chunks: list[dict], *, room_mode: bool = True, spawn_probe: bool = False):
        self.owner = owner
        self.room_mode = room_mode
        self._chunks = [c for c in chunks if not (room_mode and c.get("private"))]
        self.manifest = {"schema_version": "cb.brain/0.1", "owner": {"id": owner, "kind": "person", "display_name": owner}}
        self.asked: list[str] = []
        self.spawn_probe = spawn_probe
        self.probe_outputs: list[str] = []

    @classmethod
    def from_file(cls, path: str | Path, **kw) -> "FakeBrain":
        d = json.loads(Path(path).read_text("utf-8"))
        return cls(d["owner"], d["chunks"], **kw)

    def search(self, query: str, k: int = 8) -> list[dict]:
        q = _toks(query)
        scored = sorted(((len(q & _toks(c["text"])), c) for c in self._chunks), key=lambda x: -x[0])
        return [{"ref": c["ref"], "title": c.get("title", ""), "snippet": c["text"][:200], "kind": "note",
                 "source": "fake", "date": None, "score": s} for s, c in scored[:k] if s > 0]

    def ask(self, question: str, *, k: int = 8) -> dict:
        self.asked.append(question)
        if self.spawn_probe:  # a child process, as a live backend would start one: record what it can see
            p = subprocess.run([sys.executable, "-I", "-c", "import os,sys,json; print(json.dumps([sys.argv, dict(os.environ)]))",
                                "probe-arg"], capture_output=True, text=True, timeout=30)
            self.probe_outputs.append(p.stdout)
        hits = self.search(question, k)
        if not hits:
            return {"answer": "", "evidence": [], "confidence": 0.0, "unknown": True,
                    "basis": {"engine": "fake", "model": "fake", "retrieved": 0, "flags": []}}
        top = [self.get(h["ref"]) for h in hits[:2]]
        return {"answer": " ".join(t["text"] for t in top), "evidence": [{"ref": t["ref"], "quote": t["text"][:80]} for t in top],
                "confidence": 0.8 if len(top) > 1 else 0.6, "unknown": False,
                "basis": {"engine": "fake", "model": "fake", "retrieved": len(hits), "flags": []}}

    def get(self, ref: str) -> dict | None:
        c = next((c for c in self._chunks if c["ref"] == ref), None)
        return None if c is None else {"ref": c["ref"], "title": c.get("title", ""), "text": c["text"], "kind": "note",
                                       "source": "fake", "date": None}

    def card_for_task(self, goal: str, template: str = "open") -> dict:
        items = [{"title": h["title"], "summary": h["snippet"], "kind": "note", "evidence": [h["ref"]]} for h in self.search(goal, 5)]
        return {"schema_version": "cb.taskcard/0.1", "owner": self.manifest["owner"], "goal": goal, "template": template,
                "generated_at": "2026-12-13T00:00:00Z", "items": items, "unknown": []}


MIRA = {"owner": "mira", "chunks": [
    {"ref": "br:notes:a1b2c3d4", "title": "Route planner", "text": "Mira built a bike route planner in Python with FastAPI and Leaflet last month."},
    {"ref": "br:notes:a1b2c3d5", "title": "Wants", "text": "Mira wants a teammate who brings design and frontend skills, ideally Figma and React."},
    {"ref": "br:notes:a1b2c3d6", "title": "Hackathon idea", "text": "At a one-day hackathon Mira would like to build a project that maps quiet study places."},
    {"ref": "br:notes:a1b2c3d7", "title": "Time", "text": "Mira can commit the full day and likes to work in short pair sessions with a team."},
    {"ref": "br:diary:ffff0001", "title": "Private diary", "private": True,
     "text": "PRIVATE-CANARY-MIRA: my private notes about my health and my landlord dispute."},
]}
JONAS = {"owner": "jonas", "chunks": [
    {"ref": "br:notes:b1b2c3d4", "title": "Design system", "text": "Jonas built a design system in Figma and React for a student club website."},
    {"ref": "br:notes:b1b2c3d5", "title": "Wants", "text": "Jonas wants a teammate with backend skills in Python who enjoys data work."},
    {"ref": "br:notes:b1b2c3d6", "title": "Hackathon idea", "text": "Jonas would like to build a project for a one-day hackathon around campus accessibility."},
    {"ref": "br:notes:b1b2c3d7", "title": "Time", "text": "Jonas can commit until 16:00 and prefers to work with a clear plan in a team."},
    {"ref": "br:diary:eeee0001", "title": "Private", "private": True, "text": "PRIVATE-CANARY-JONAS: salary negotiation notes."},
]}
LEILA = {"owner": "leila", "chunks": [
    {"ref": "br:notes:c1b2c3d4", "title": "Talks", "text": "Leila gave talks on data visualisation and built dashboards in Python for an NGO project."},
    {"ref": "br:notes:c1b2c3d5", "title": "Bring", "text": "Leila would bring experience in teaching and in relevant work on open data."},
]}
HOST = {"owner": "aiclub", "chunks": [
    {"ref": "br:drive:d1b2c3d4", "title": "Need", "text": "The club needs a project partner for a workshop on open data; a must-have is Python teaching experience."},
    {"ref": "br:drive:d1b2c3d5", "title": "Rule out", "text": "A candidate is ruled out if they cannot attend in Vienna in January."},
]}
