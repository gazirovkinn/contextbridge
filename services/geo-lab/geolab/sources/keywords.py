"""Keyword demand sources (owner: B3).

get_source(name, path=None) -> source with .name and .questions(topic, market) -> [{"text", "volume"}]
  name: "fixture" (JSON list in tests/fixtures/b3/keywords_fixture.json or `path`),
        "ahrefs"  (CSV export of Keywords Explorer, `path` required),
        "semrush" (CSV export of Keyword Magic Tool / Keyword Overview, `path` required).

The team has Ahrefs and Semrush subscriptions (at Fedya's) but no API access here, so only exports are read.
ASSUMED EXPORT COLUMNS (not verified against a real 2026 export; header matching is case-insensitive and tolerant):
  Ahrefs:  "Keyword", "Volume" (also "Search volume"), optional "Country", "Difficulty"/"KD", "CPC",
           "Parent Keyword", "Traffic potential", "Intents". Encoding UTF-8 or UTF-16 (Excel export), comma or tab.
  Semrush: "Keyword", "Volume" (also "Search Volume"), optional "Intent", "Keyword Difficulty", "CPC (USD)"/"CPC (EUR)",
           "Competitive Density", "SERP Features", "Trend". Encoding UTF-8, comma or semicolon.
"""
from __future__ import annotations

import csv
import io
import json
import re
from pathlib import Path

from .. import PROJECT_DIR

FIXTURE_PATH = PROJECT_DIR / "tests" / "fixtures" / "b3" / "keywords_fixture.json"
ASSUMED_COLUMNS = {
    "ahrefs": {"keyword": ["keyword"], "volume": ["volume", "search volume"], "status": "not verified"},
    "semrush": {"keyword": ["keyword"], "volume": ["volume", "search volume"], "intent": ["intent", "intents"],
                "status": "not verified"},
}
_QUESTION = re.compile(r"\?|^(who|what|where|which|how|best|top|cheap|is|are|can|wo|was|wie|welche[rs]?|beste[rn]?|"
                       r"günstig\w*|gibt es|kann)\b", re.I)


def read_text_any(path) -> str:
    raw = Path(path).read_bytes()
    if raw.startswith(b"\xff\xfe") or raw.startswith(b"\xfe\xff"):
        return raw.decode("utf-16")
    if raw.startswith(b"\xef\xbb\xbf"):
        return raw[3:].decode("utf-8")
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        return raw.decode("latin-1")


def read_rows(path) -> list[dict]:
    text = read_text_any(path)
    sample = text[:4096]
    try:
        dialect = csv.Sniffer().sniff(sample, delimiters=",;\t")
    except csv.Error:
        dialect = csv.excel
    reader = csv.DictReader(io.StringIO(text), dialect=dialect)
    return [{(k or "").strip().lower(): (v or "").strip() for k, v in r.items()} for r in reader]


def _pick(row: dict, names: list[str]) -> str:
    for n in names:
        if n in row and row[n] != "":
            return row[n]
    return ""


def _num(s: str) -> float:
    s = (s or "").replace(" ", "").replace(" ", "").replace(",", "")
    m = re.match(r"^(\d+(?:\.\d+)?)([kKmM]?)", s)
    if not m:
        return 0.0
    v = float(m.group(1))
    return v * (1000 if m.group(2).lower() == "k" else 1_000_000 if m.group(2).lower() == "m" else 1)


def _match(text: str, topic: str, market: str) -> bool:
    t = text.lower()
    words = [w for w in re.findall(r"[a-zäöüß]{3,}", (topic or "").lower()) if w not in ("the", "and", "for", "space")]
    topic_ok = not words or any(w in t for w in words)
    return topic_ok


class _Base:
    name = "fixture"

    def __init__(self, rows: list[dict]):
        self.rows = rows

    def questions(self, topic: str, market: str = "", questions_only: bool = False) -> list[dict]:
        out = []
        for r in self.rows:
            if not _match(r["text"], topic, market):
                continue
            if questions_only and not _QUESTION.search(r["text"]):
                continue
            out.append({"text": r["text"], "volume": r["volume"], **({"intent": r["intent"]} if r.get("intent") else {})})
        return sorted(out, key=lambda x: -x["volume"])


class FixtureSource(_Base):
    name = "fixture"

    def __init__(self, path=None):
        data = json.loads(Path(path or FIXTURE_PATH).read_text(encoding="utf-8"))
        super().__init__([{"text": d["text"], "volume": float(d.get("volume") or 0), "intent": d.get("intent", "")} for d in data])


class AhrefsCsvSource(_Base):
    name = "ahrefs"

    def __init__(self, path):
        cols = ASSUMED_COLUMNS["ahrefs"]
        rows = []
        for r in read_rows(path):
            kw = _pick(r, cols["keyword"])
            if kw:
                rows.append({"text": kw, "volume": _num(_pick(r, cols["volume"])), "intent": r.get("intents", "")})
        super().__init__(rows)


class SemrushCsvSource(_Base):
    name = "semrush"

    def __init__(self, path):
        cols = ASSUMED_COLUMNS["semrush"]
        rows = []
        for r in read_rows(path):
            kw = _pick(r, cols["keyword"])
            if kw:
                rows.append({"text": kw, "volume": _num(_pick(r, cols["volume"])), "intent": _pick(r, cols["intent"])})
        super().__init__(rows)


def get_source(name: str, path=None):
    name = (name or "fixture").lower()
    if name == "fixture":
        return FixtureSource(path)
    if name in ("ahrefs", "semrush"):
        if not path:
            raise ValueError(f"{name}: pass the path of a CSV export (no API access in this project)")
        return AhrefsCsvSource(path) if name == "ahrefs" else SemrushCsvSource(path)
    raise ValueError(f"unknown keyword source {name!r}: fixture|ahrefs|semrush")
