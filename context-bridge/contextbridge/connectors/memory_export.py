"""Memory-export connector (DESIGN 16.7): the person runs `docs/MEMORY_EXPORT_PROMPT.md` in their own assistant,
reads and edits the answer, and saves it to a file. Raw chats never leave the assistant.

Expected format (the prompt asks for it; the parser tolerates the usual deviations of an assistant):

    # CONTEXT CARD MEMORY EXPORT v1
    ## BUILT
    - 2026-11 | mcp, python | Built a read-only MCP server for Postgres used by a support agent.
    ## WROTE
    ## ASKED
    ## WORKING_ON
    ## LOOKING_FOR
    ## CAN_GIVE

One Evidence per line. Kind: BUILT -> built, WROTE -> wrote, ASKED -> asked, the other three -> wrote.
Every line is self-reported (`meta.self_reported = True`): never public, and by itself never enough for
`confirmed` (rule in card.py). Tolerated: missing `#` marks, other heading wording ("Things I built",
"Questions I asked", "Currently working on", German headings), bullets `-`, `*`, `•`, `1.`, separators `|`,
` — `, ` - `, `;`, dates in brackets or missing, missing topics, a chatty preamble or footer, code fences.
"""
from __future__ import annotations

import re
from pathlib import Path

from .base import Evidence, make_evidence

SECTION_KIND = {"built": "built", "wrote": "wrote", "asked": "asked", "working_on": "wrote",
                "looking_for": "wrote", "can_give": "wrote"}

_HEADINGS = [
    ("built", r"built|things i built|projects? (i )?built|gebaut|erstellt"),
    ("wrote", r"wrote|written|wrote or explained|wrote/explained|explained|wrote and explained|geschrieben|erklärt"),
    ("asked", r"asked|asked about|questions( i asked)?|gefragt|fragen"),
    ("working_on", r"working[ _]on|currently( working on)?|now|in progress|current work|aktuell|arbeite an"),
    ("looking_for", r"looking[ _]for|seeking|needs?|suche|gesucht"),
    ("can_give", r"can[ _]give|can offer|can help( with)?|offers?|biete|kann geben"),
]
_HEAD_RX = [(sec, re.compile(rf"^\s*(?:#+\s*)?(?:\*\*)?\s*(?:{pat})\s*:?\s*(?:\*\*)?\s*:?\s*(?:\(.*\))?\s*$", re.I))
            for sec, pat in _HEADINGS]
_BULLET = re.compile(r"^\s*(?:[-*•]|\d+[.)])\s+(.*\S)\s*$")
_DATE = re.compile(r"^\[?\s*((?:19|20)\d{2}(?:-\d{2}(?:-\d{2})?)?|unknown|undated|n/?a|\?)\s*\]?$", re.I)
_DATE_ANY = re.compile(r"\[?\b((?:19|20)\d{2}-\d{2}(?:-\d{2})?|(?:19|20)\d{2})\b\]?")
_SPLIT = re.compile(r"\s*\|\s*|\s+[—–]\s+|\s+-\s+|\s*;\s*")


def _section_of(line: str) -> str | None:
    for sec, rx in _HEAD_RX:
        if rx.match(line):
            return sec
    return None


def _looks_like_topics(s: str) -> bool:
    """'mcp, python' / 'geo' : short, lowercase-ish tag list, no sentence."""
    words = s.split()
    return 0 < len(words) <= 6 and not s.endswith(".") and (("," in s) or len(words) <= 2) and s == s.lower()


def parse_line(body: str) -> dict:
    """'<date> | <topics> | <text>' with tolerance. Returns {date, topics, text}."""
    parts = [p.strip() for p in _SPLIT.split(body, maxsplit=2)]
    date, topics, text = None, [], body.strip()
    if len(parts) == 3 and _DATE.match(parts[0]):
        d = _DATE.match(parts[0]).group(1)
        date = d if d[0].isdigit() else None
        topics = [t.strip().lower() for t in re.split(r"[,/]", parts[1]) if t.strip()]
        text = parts[2]
    elif len(parts) >= 2 and _DATE.match(parts[0]):
        d = _DATE.match(parts[0]).group(1)
        date = d if d[0].isdigit() else None
        text = body.split(parts[0], 1)[1].lstrip(" |—–-;")
    elif len(parts) >= 2 and _looks_like_topics(parts[0]):
        topics = [t.strip().lower() for t in re.split(r"[,/]", parts[0]) if t.strip()]
        text = body.split(parts[0], 1)[1].lstrip(" |—–-;")
    else:
        # a date only counts at the start of the line or in brackets: "[2026-11] ...", "... (2026-11)"
        m = re.match(r"^\[?\s*((?:19|20)\d{2}(?:-\d{2}(?:-\d{2})?)?)\s*\]?[:,]?\s+", body) or \
            re.search(r"[(\[]\s*((?:19|20)\d{2}(?:-\d{2}(?:-\d{2})?)?)\s*[)\]]", body)
        if m:
            date = m.group(1)
            text = (body[:m.start()] + " " + body[m.end():]).strip(" |—–-;")
    text = re.sub(r"\s*\((?:topics?|tags?):\s*([^)]*)\)\s*$", "", text, flags=re.I)
    m = re.search(r"\((?:topics?|tags?):\s*([^)]*)\)", body, re.I)
    if m and not topics:
        topics = [t.strip().lower() for t in m.group(1).split(",") if t.strip()]
    return {"date": date, "topics": topics, "text": text.strip()}


class MemoryExportConnector:
    name = "memory_export"

    def collect(self, source: str, **opts) -> list[Evidence]:
        path = Path(source)
        return self.parse(path.read_text("utf-8"), locator_base=path.name)

    def parse(self, text: str, locator_base: str = "memory_export.md") -> list[Evidence]:
        out: list[Evidence] = []
        section: str | None = None
        for n, raw in enumerate(text.splitlines(), start=1):
            line = raw.strip()
            if not line or line.startswith("```"):
                continue
            sec = _section_of(line) if not _BULLET.match(line) else None
            if sec:
                section = sec
                continue
            if line.startswith("#"):
                section = None                # unknown heading (title, "Notes", ...): lines below are not evidence
                continue
            m = _BULLET.match(line)
            if not m or section is None:
                continue                      # preamble, footer, free prose: not evidence
            rec = parse_line(m.group(1))
            if len(rec["text"].split()) < 3:
                continue
            kind = SECTION_KIND[section]
            meta = {"self_reported": True, "memory_section": section, "declared_topics": rec["topics"],
                    "source": "assistant memory export"}
            title = f"Assistant memory: {section.replace('_', ' ')}"
            out.append(make_evidence("memory_export", kind, f"{locator_base}#L{n}", title, rec["text"],
                                     rec["date"], False, meta))
        return out
