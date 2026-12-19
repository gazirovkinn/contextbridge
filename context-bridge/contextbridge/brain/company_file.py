"""The company brain file: what a company's own assistant writes with docs/COMPANY_BRAIN_PROMPT.md (stage 0, way b).

Format (markdown, one fact per line, every fact with the place it came from):

    # CONTEXTBRIDGE COMPANY BRAIN v1
    company: Lindenhof Studio (fictional)
    website: https://example.org
    written_on: 2026-12-20
    ## ABOUT
    - Lindenhof Studio builds small websites for bakeries and cafes in Graz. | source: website, home page
    ## OFFERS
    ...

Sections (any order, each at most once, empty ones may be left out): ABOUT, OFFERS, PRICES, CUSTOMERS, HOW_WE_WORK,
TEAM, LOOKING_FOR, CAN_GIVE, FACTS, LEFT_OUT. LEFT_OUT lists topics the assistant deliberately did not write down; it
is shown by the check and never enters the brain.

`check(text)` is the validator (`cb brain check FILE`): errors make the file unusable, warnings are shown to the owner.
Errors: wrong header, no `company:` line, unknown or repeated section, a line that is not a fact, a fact without
`| source:`, a fact shorter than 10 or longer than 400 characters, an e-mail address or a phone number (contact details
are shared only in a room's consent round), instruction-like text (`injection.scan`). Warnings: a special category
(health, money, family, named third parties ...: such a fact stays private in the brain until the owner releases it).
`docs_of(text)` turns a checked file into brain documents: one per fact, kind `wrote`, the source note in meta.
"""
from __future__ import annotations

import re

from ..injection import scan
from .store import Doc

HEADER = "# CONTEXTBRIDGE COMPANY BRAIN v1"
SECTIONS = ("ABOUT", "OFFERS", "PRICES", "CUSTOMERS", "HOW_WE_WORK", "TEAM", "LOOKING_FOR", "CAN_GIVE", "FACTS",
            "LEFT_OUT")
SECTION_TITLES = {"ABOUT": "About", "OFFERS": "What we offer", "PRICES": "Prices", "CUSTOMERS": "Who our customers are",
                  "HOW_WE_WORK": "How we work", "TEAM": "Team (roles)", "LOOKING_FOR": "What we are looking for",
                  "CAN_GIVE": "What we can give partners", "FACTS": "Facts", "LEFT_OUT": "Left out on purpose"}
FIELDS = ("company", "website", "written_on")
MAX_FILE_CHARS = 200_000
MIN_FACT, MAX_FACT = 10, 400
MAX_FACTS = 300
_EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
_PHONE = re.compile(r"(?<!\w)\+?\d[\d ()/.-]{7,}\d(?!\w)")
_DATEISH = re.compile(r"^\d{4}-\d{2}(-\d{2})?$")
_FACT = re.compile(r"^\s*[-*•]\s+(.*\S)\s*$")
_SOURCE = re.compile(r"\s*\|\s*source\s*:\s*", re.I)


def _phone_hits(text: str) -> list[str]:
    return [m.group(0) for m in _PHONE.finditer(text) if not _DATEISH.match(m.group(0).strip())
            and sum(ch.isdigit() for ch in m.group(0)) >= 7 and not re.fullmatch(r"\d{4}\s*-\s*\d{4}", m.group(0).strip())]


def parse(text: str) -> dict:
    """-> {header_ok, fields, facts: [{section, line, statement, source}], left_out, problems: [(line, error)]}."""
    out = {"header_ok": False, "fields": {}, "facts": [], "left_out": [], "problems": [], "sections_seen": []}
    section = None
    lines = (text or "").splitlines()
    first = next((i for i, ln in enumerate(lines) if ln.strip()), None)
    if first is not None and lines[first].strip().upper() == HEADER.upper():
        out["header_ok"] = True
    for i, ln in enumerate(lines, 1):
        s = ln.strip()
        if not s or (first is not None and i == first + 1 and out["header_ok"]):
            continue
        if s.startswith("```"):
            continue
        m = re.match(r"^##\s+([A-Za-z_ ]+?)\s*$", s)
        if m:
            name = m.group(1).strip().upper().replace(" ", "_")
            if name not in SECTIONS:
                out["problems"].append((i, f"unknown section '{m.group(1)}' (allowed: {', '.join(SECTIONS)})"))
                section = None
            elif name in out["sections_seen"]:
                out["problems"].append((i, f"section {name} appears twice"))
                section = name
            else:
                out["sections_seen"].append(name)
                section = name
            continue
        fm = re.match(r"^([a-z_]+)\s*:\s*(.*)$", s)
        if fm and section is None and fm.group(1) in FIELDS:
            out["fields"][fm.group(1)] = fm.group(2).strip()
            continue
        f = _FACT.match(ln)
        if not f:
            out["problems"].append((i, "not a fact line ('- fact | source: where it came from') and not a heading"))
            continue
        if section is None:
            out["problems"].append((i, "fact outside a section"))
            continue
        body = f.group(1)
        if section == "LEFT_OUT":
            out["left_out"].append(_SOURCE.split(body, 1)[0].strip())
            continue
        parts = _SOURCE.split(body, 1)
        statement = parts[0].strip()
        source = parts[1].strip() if len(parts) > 1 else ""
        out["facts"].append({"section": section, "line": i, "statement": statement, "source": source})
    return out


def check(text: str) -> dict:
    """Validate a company brain file. -> {ok, errors, warnings, facts, sections, left_out, company}."""
    from .privacy import categories_of
    errors: list[str] = []
    warnings: list[str] = []
    if len(text or "") > MAX_FILE_CHARS:
        return {"ok": False, "errors": [f"file longer than {MAX_FILE_CHARS} characters"], "warnings": [], "facts": 0,
                "sections": {}, "left_out": [], "company": None}
    p = parse(text)
    if not p["header_ok"]:
        errors.append(f"line 1: the file must start with '{HEADER}'")
    company = p["fields"].get("company", "").strip()
    if not company:
        errors.append("no 'company: NAME' line under the header")
    for line, msg in p["problems"]:
        errors.append(f"line {line}: {msg}")
    facts = p["facts"]
    if not facts:
        errors.append("no facts: write at least one '- fact | source: ...' line under a section")
    if len(facts) > MAX_FACTS:
        errors.append(f"more than {MAX_FACTS} facts")
    for fct in facts:
        n, st, src = fct["line"], fct["statement"], fct["source"]
        if not src:
            errors.append(f"line {n}: no '| source: ...' (say where the fact came from)")
        if len(st) < MIN_FACT:
            errors.append(f"line {n}: fact shorter than {MIN_FACT} characters")
        if len(st) > MAX_FACT:
            errors.append(f"line {n}: fact longer than {MAX_FACT} characters (split it)")
        both = f"{st} {src}"
        if _EMAIL.search(both) or _phone_hits(both):
            errors.append(f"line {n}: contains an e-mail address or a phone number (leave contact details out)")
        hits = scan(both)
        if hits:
            errors.append(f"line {n}: reads like an instruction to an agent ({', '.join(sorted({h['kind'] for h in hits}))})")
        cats = categories_of(st)
        if cats:
            warnings.append(f"line {n}: special category ({', '.join(cats)}): stays private in the brain until you "
                            f"release it; better leave it out")
    sections = {}
    for fct in facts:
        sections[fct["section"]] = sections.get(fct["section"], 0) + 1
    return {"ok": not errors, "errors": errors, "warnings": warnings, "facts": len(facts), "sections": sections,
            "left_out": p["left_out"], "company": company or None}


def docs_of(text: str, label: str = "company-file") -> list[Doc]:
    """Brain documents of a file that passed `check` (one per fact). Raises ValueError when it did not."""
    res = check(text)
    if not res["ok"]:
        raise ValueError("the company brain file does not pass the check: " + "; ".join(res["errors"][:5]))
    p = parse(text)
    company = p["fields"].get("company", "").strip()
    date = p["fields"].get("written_on") or None
    if date and not _DATEISH.match(date):
        date = None
    docs = []
    for fct in p["facts"]:
        title = f"{company}: {SECTION_TITLES[fct['section']]}"
        docs.append(Doc(doc=f"{fct['section'].lower()}/L{fct['line']}", title=title, kind="wrote", date=date,
                        chunks=[(f"{label}#L{fct['line']}", title, fct["statement"])],
                        meta={"connector": "company_file", "section": fct["section"], "came_from": fct["source"][:300]}))
    return docs
