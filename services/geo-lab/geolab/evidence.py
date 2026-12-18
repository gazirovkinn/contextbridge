"""Evidence base of GEO experiments (owner: B3).

convert_csv(csv_path, out_path) -> int   OtterlyAI "Experiment List" CSV -> evidence_base.json (DESIGN section 5)
load_evidence(path=None) -> list         prefers research/R3-otterly/evidence_base.json when it validates

Verdict = whether the named tactic raised AI visibility/citations, by rule from the Results text
(verdict_rule), then corrected by hand in OVERRIDES after reading every row (reason kept).
Researcher names are not carried over.
"""
from __future__ import annotations

import csv
import json
import re
from pathlib import Path

from . import PROJECT_DIR

VERDICTS = ("works", "does_not_work", "mixed", "pending", "unknown")
VERDICT_ALIASES = {"running": "pending", "in_progress": "pending", "planned": "pending", "doesnt_work": "does_not_work",
                   "does not work": "does_not_work", "inconclusive": "unknown"}
LOCAL_PATH = PROJECT_DIR / "evidence" / "evidence_base.json"
R3_PATH = PROJECT_DIR.parent / "research" / "R3-otterly" / "evidence_base.json"
CSV_DEFAULT = Path.home() / "Downloads" / "Public GEO Experiments - OtterlyAI - Experiment List.csv"

# Hand corrections after reading all rows (12.12.2026, B3). number -> (verdict, reason)
OVERRIDES: dict[int, tuple[str, str]] = {
    5: ("works", "the word 'only' refers to YouTube Shorts; long-form videos are the confirmed tactic (94% of AI video citations)"),
    10: ("mixed", "the list says 'Doesn't work' but the same text reports moderate impact on some platforms; black hat, never recommended"),
    14: ("mixed", "clean URLs +24% citations, but no effect of URL length, depth or slug format"),
    22: ("mixed", "the 'confirmed' finding is that removed pages keep being cited (35% after deletion; Claude 78%), so updating "
                  "outdated pages does not fix answers quickly"),
    27: ("works", "the word 'only' refers to the videos (cited by 4 engines); the written blogs, i.e. the tactic, were cited by all 7"),
}


def verdict_rule(results: str, status: str) -> str:
    t = (results or "").strip().lower()
    s = (status or "").strip().lower()
    if s == "archived":
        return "unknown"
    if not t or t.startswith(("to be studied", "study in progress")) or s in ("in progress", "to do"):
        return "pending"
    if t.startswith("study findings") or "gender gap" in t:
        return "unknown"
    if "inconclusive" in t:
        return "unknown"
    if "doesn't work" in t or "does not work" in t:
        return "mixed" if "partially" in t else "does_not_work"
    if t.startswith("confirmed"):
        if any(k in t for k in ("only for", "but only", "but conditional", "no advantage", "little to no", " only ")):
            return "mixed"
        return "works"
    if "directional" in t:
        return "mixed"
    return "unknown"


def _difficulty(d: str) -> str:
    return (d or "").strip()


def convert_csv(csv_path=CSV_DEFAULT, out_path=LOCAL_PATH) -> int:
    with open(csv_path, encoding="utf-8-sig", newline="") as f:
        rows = list(csv.reader(f))
    header = [h.strip() for h in rows[0]]
    idx = {h: i for i, h in enumerate(header)}

    def col(r, name):
        i = idx.get(name)
        return (r[i] if i is not None and i < len(r) else "").strip()

    items = []
    for line_no, r in enumerate(rows[1:], start=2):
        tactic = re.sub(r"\s+", " ", col(r, "GEO Tactic / Experiment")).strip(" ·")
        if not tactic:
            continue  # empty placeholder rows at the end of the list
        num_raw = col(r, "# Experiment")
        num = int(num_raw) if num_raw.isdigit() else None
        status = col(r, "Status")
        results = re.sub(r"[ \t]+", " ", col(r, "Results")).strip()
        rule = verdict_rule(results, status)
        verdict, reason = rule, ""
        if num in OVERRIDES:
            verdict, reason = OVERRIDES[num]
        items.append({
            "id": f"otterly-{num}" if num is not None else f"otterly-row{line_no}",
            "number": num,
            "tactic": tactic,
            "type": col(r, "Type"),
            "difficulty": _difficulty(col(r, "Difficulty")),
            "status": status,
            "hypothesis": re.sub(r"\s+", " ", col(r, "Hypothesis / Description")),
            "result": results,
            "verdict": verdict,
            "verdict_rule": rule,
            "verdict_override_reason": reason,
            "url": col(r, "Publication of GEO Experiment"),
            "start": col(r, "Start Date Experiment"),
            "end": col(r, "End Date Experiment"),
            "source": "OtterlyAI public GEO experiment list (CSV export, 12.12.2026)",
        })
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(items, ensure_ascii=False, indent=1), encoding="utf-8")
    return len(items)


def normalise(items) -> list[dict] | None:
    """Validate the DESIGN shape; return normalised copies or None if the file does not fit."""
    if not isinstance(items, list) or not items:
        return None
    out = []
    for it in items:
        if not isinstance(it, dict) or not isinstance(it.get("id"), str) or not isinstance(it.get("tactic"), (str, type(None))):
            return None
        if "verdict" not in it or "url" not in it:
            return None
        v = str(it.get("verdict") or "unknown").strip().lower()
        v = VERDICT_ALIASES.get(v, v)
        if v not in VERDICTS:
            return None
        x = dict(it)
        x["verdict"] = v
        x["url"] = it.get("url") or ""
        x["tactic"] = it.get("tactic") or ""
        for k in ("type", "difficulty", "status", "hypothesis", "result"):
            x[k] = it.get(k) or ""
        if x.get("number") is None:
            x["number"] = number_of(x["id"])
        out.append(x)
    return out


def number_of(eid: str):
    m = re.match(r"^otterly-(?:exp-)?0*(\d+)$", eid or "")
    return int(m.group(1)) if m else None


# ---------------------------------------------------------------- evidence levels, settings, engines (round 3)

R4_PATH = PROJECT_DIR.parent / "research" / "R4-geo-science" / "data.json"
LEVELS = ("high", "medium", "low")
SOURCE_TYPES = ("peer_reviewed", "preprint", "vendor_experiment", "descriptive_study")
ENGINE_PATTERNS = [
    ("google-ai-overviews", r"\bAI Overviews?\b|\bAIO\b|Google AI Overview"),
    ("google-ai-mode", r"\bAI Mode\b"),
    ("chatgpt", r"ChatGPT|\bGPT-?\d|gpt-\d|\bo3\b|\bo4-mini\b|OpenAI"),
    ("claude", r"\bClaude\b|claude-"),
    ("gemini", r"\bGemini\b"),
    ("perplexity", r"Perplexity|\bsonar"),
    ("copilot", r"Copilot|\bBing\b"),
    ("grok", r"\bGrok\b"),
    ("meta-ai", r"Meta AI"),
]


def engines_in(text: str) -> list[str]:
    """Engine families named in a source text (only what the text says)."""
    return [fam for fam, rx in ENGINE_PATTERNS if re.search(rx, text or "")]


def _first_sentence(s: str, limit: int = 240) -> str:
    """The source's own method line as one sentence (parts joined by commas), at most `limit` characters."""
    s = re.sub(r"\s+", " ", s or "").strip()
    s = re.sub(r"^Write-up(?: \([^)]*\))?:\s*", "", s)
    if not s:
        return ""
    s = s.replace("; ", ", ").rstrip(" .;") + "."
    return s if len(s) <= limit else s[:limit - 1].rsplit(" ", 1)[0].rstrip(",;") + "…"


def enrich_otterly(it: dict) -> dict:
    """evidence_level from R3's `confidence` (never invented), source_type from R3's `kind`, setting from
    `sample_or_method`, engines named in the result/effect/method text."""
    x = dict(it)
    conf = str(it.get("confidence") or "").lower()
    if conf in LEVELS:
        x["evidence_level"], x["evidence_level_reason"] = conf, "R3 confidence"
    else:
        x["evidence_level"] = "low"
        x["evidence_level_reason"] = "no confidence given by the source file; low by rule"
    kind = it.get("kind") or ""
    x["source_type"] = "descriptive_study" if kind == "descriptive_study" else "vendor_experiment"
    x.setdefault("source_label", "OtterlyAI")
    x["evidence_setting"] = _first_sentence(it.get("sample_or_method") or "") or "not stated in the source file"
    x["engines"] = engines_in(" ".join(str(it.get(k) or "") for k in ("effect_size", "result", "sample_or_method")))
    return x


# Hand mapping after reading R4 (12.12.2026): paper -> items. `claim` is the index of the R4 what_works claim the
# item belongs to; the level is that claim's strength as R4 states it (strong -> high, medium -> medium,
# weak... -> low). No claim -> low with the reason. verdict is the paper's own finding about the named tactic.
PAPER_ITEMS = {
    "c_seo_bench": [("retrieval", "Being high in the engine's retrieved context (retrievability, classic SEO)", "works", 0),
                    ("rewrites", "GEO text rewrites (statistics, quotations, fluency) of a page already in context", "does_not_work", 0)],
    "martinez2026_survey": [("", "Relevance and context position as the most reproducible levers (survey of 45 studies)", "works", 0)],
    "pfrommer2024": [("", "Earlier position in the engine's context and the brand-name prior drive recommendations", "works", 0)],
    "wan2024_convincing": [("", "Relevance of page text to the query beats credibility styling", "works", 0)],
    "chen2025_dominate": [("", "Presence in third-party earned media for unbranded 'best X' queries", "works", 1)],
    "kumar2026_ranqo": [("", "Share of citations going to corporate websites (vendor data, mostly branded prompts)", "unknown", 1)],
    "chu_hou2026_incumbent": [("", "Concrete verifiable advantages (ratings, specs) override brand bias", "works", 2)],
    "zhang2026_absorption": [("", "Structured, query-aligned pages with numbers and comparisons shape answers more", "works", 2)],
    "aggarwal2024": [("", "Adding quotations, statistics and citations to a page already in a fixed top-5 context", "mixed", 3)],
    "autogeo2026": [("", "Engine-specific rules beat universal ones", "works", 4)],
    "nestaas2025": [("", "Black-hat manipulation (preference manipulation, prompt injection) of production engines", "works", 6)],
}


def _source_type(venue: str) -> str:
    v = (venue or "").lower()
    if "peer reviewed" in v and "not peer reviewed" not in v:
        return "peer_reviewed"
    if "preprint" in v or "arxiv" in v:
        return "preprint"
    return "descriptive_study"


def _strength_level(strength: str) -> str:
    st = (strength or "").lower()
    if st.startswith("strong"):
        return "high"
    if st.startswith("medium"):
        return "medium"
    return "low"


def load_papers(path=None) -> list[dict]:
    """R4 papers in the evidence shape: id paper-<slug>[-<part>], tactic, verdict, url, source_type,
    evidence_level (+ reason), evidence_setting, engines."""
    try:
        d = json.loads(Path(path or R4_PATH).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    claims = d.get("what_works") or []
    out = []
    for p in d.get("papers") or []:
        pid = p.get("id")
        if not pid or not p.get("url"):
            continue
        st = _source_type(p.get("venue", ""))
        if pid == "kumar2026_ranqo":
            st = "descriptive_study"  # vendor study on its own customer data
        parts = PAPER_ITEMS.get(pid) or [("", _first_sentence(p.get("implication") or p.get("title") or "", 200), "unknown", None)]
        for suffix, tactic, verdict, ci in parts:
            if ci is not None and ci < len(claims):
                level = _strength_level(claims[ci].get("strength", ""))
                reason = f"R4 strength of claim: {claims[ci].get('strength')}"
            else:
                level, reason = "low", "R4 gives no strength rating for this paper as evidence for a tactic; low by rule"
            out.append({
                "id": f"paper-{pid}" + (f"-{suffix}" if suffix else ""), "number": None, "tactic": tactic,
                "type": "Paper", "difficulty": "", "status": "Published", "hypothesis": p.get("title", ""),
                "result": p.get("key_numbers", ""), "verdict": verdict, "url": p["url"],
                "source_type": st, "source_label": f"{p.get('authors', '').split(',')[0]} {p.get('year', '')}: {p.get('title', '')}".strip(),
                "venue": p.get("venue", ""), "evidence_level": level, "evidence_level_reason": reason,
                "evidence_setting": _first_sentence(p.get("method") or "", 240) or "not stated",
                "engines": engines_in(p.get("method", "") + " " + p.get("key_numbers", "")),
                "reliability": p.get("reliability", ""), "implication": p.get("implication", ""),
                "_loaded_from": str(path or R4_PATH),
            })
    return out


def load_evidence(path=None, include_papers: bool = True) -> list:
    """OtterlyAI items (explicit path, else R3's file if it validates, else the local file), enriched with
    evidence_level / source_type / evidence_setting / engines, plus the R4 papers as a second source."""
    candidates = [Path(path)] if path else [R3_PATH, LOCAL_PATH]
    items: list = []
    for p in candidates:
        try:
            got = normalise(json.loads(Path(p).read_text(encoding="utf-8")))
        except (OSError, ValueError):
            got = None
        if got:
            for it in got:
                it.setdefault("_loaded_from", str(p))
            items = [enrich_otterly(it) if not it.get("id", "").startswith("paper-") else it for it in got]
            break
    if include_papers and path is None:
        have = {it["id"] for it in items}
        items += [p for p in load_papers() if p["id"] not in have]
    return items


def evidence_counts(evidence: list) -> dict:
    """Counts by source and by level, for the report."""
    out: dict = {}
    for it in evidence:
        src = "paper" if it["id"].startswith("paper-") else "otterly"
        d = out.setdefault(src, {"items": 0, "levels": {l: 0 for l in LEVELS}, "source_types": {}, "verdicts": {}})
        d["items"] += 1
        d["levels"][it.get("evidence_level", "low")] = d["levels"].get(it.get("evidence_level", "low"), 0) + 1
        d["source_types"][it.get("source_type", "")] = d["source_types"].get(it.get("source_type", ""), 0) + 1
        d["verdicts"][it["verdict"]] = d["verdicts"].get(it["verdict"], 0) + 1
    return out


def loaded_from(evidence: list) -> str:
    return evidence[0].get("_loaded_from", "") if evidence else ""


def by_number(evidence: list) -> dict[int, dict]:
    out = {}
    for it in evidence:
        n = it.get("number") if it.get("number") is not None else number_of(it.get("id", ""))
        if n is not None and n not in out:
            out[n] = it
    return out


def by_id(evidence: list) -> dict[str, dict]:
    return {it["id"]: it for it in evidence}


def verdict_counts(evidence: list) -> dict[str, int]:
    c = {v: 0 for v in VERDICTS}
    for it in evidence:
        c[it["verdict"]] = c.get(it["verdict"], 0) + 1
    return c


if __name__ == "__main__":  # python3 -m geolab.evidence
    n = convert_csv()
    ev = load_evidence(LOCAL_PATH)
    print(n, verdict_counts(ev), "overrides:", len(OVERRIDES))
