"""Evidence helpers shared by connectors, extractors and the builder: text splitting, taxonomy matching,
sensitive-pattern detection, evidence.jsonl io. Raw evidence never leaves the owner's machine."""
from __future__ import annotations

import json
import re
from collections import Counter
from functools import lru_cache
from pathlib import Path
from typing import Iterable

from .connectors.base import Evidence

TAXONOMY_PATH = Path(__file__).resolve().parent / "taxonomy.json"

# ---------------------------------------------------------------- frontmatter and markdown

def parse_frontmatter(text: str) -> tuple[dict, str, int]:
    """Minimal YAML-subset frontmatter: `key: value` and `key: [a, b]`. Returns (meta, body, body_start_line)."""
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        return {}, text, 1
    meta: dict = {}
    for i in range(1, len(lines)):
        ln = lines[i]
        if ln.strip() == "---":
            return meta, "\n".join(lines[i + 1:]), i + 2
        m = re.match(r"^([A-Za-z_][\w-]*)\s*:\s*(.*)$", ln)
        if not m:
            continue
        key, val = m.group(1), m.group(2).strip()
        if val.startswith("[") and val.endswith("]"):
            meta[key] = [v.strip().strip("'\"") for v in val[1:-1].split(",") if v.strip()]
        else:
            meta[key] = val.strip("'\"")
    return {}, text, 1          # unterminated frontmatter: treat as body


_FENCE = re.compile(r"^\s*```")


def strip_code_blocks(text: str) -> str:
    """Drop fenced code blocks (logs, configs). They stay in raw evidence but never become summaries or facts."""
    out, inside = [], False
    for ln in text.splitlines():
        if _FENCE.match(ln):
            inside = not inside
            continue
        if not inside:
            out.append(ln)
    return "\n".join(out)


_KV_LINE = re.compile(r"^([A-Z][A-Za-z ]{1,20}):\s+(\S.{0,150})$")
_SENT_SPLIT = re.compile(r"(?<=[.!?])\s+(?=[\"'(A-ZÄÖÜ0-9])")


def sentences(text: str) -> list[str]:
    """Sentences in document order. Headings and code blocks are skipped; short `Key: value` lines count as one
    sentence each; other lines of a paragraph are joined before splitting."""
    out: list[str] = []
    para: list[str] = []

    def flush():
        if para:
            joined = " ".join(p.strip() for p in para).strip()
            for s in _SENT_SPLIT.split(joined):
                s = s.strip()
                if s:
                    out.append(s)
            para.clear()

    for ln in strip_code_blocks(text).splitlines():
        s = ln.strip()
        if not s:
            flush()
            continue
        if s.startswith("#"):
            flush()
            continue
        s = re.sub(r"^[-*]\s+", "", s)
        if _KV_LINE.match(s):
            flush()
            out.append(s)
            continue
        para.append(s)
    flush()
    return out


def clip(s: str, limit: int) -> str:
    """Shorten to at most `limit` characters, preferring a clause boundary; adds an ellipsis when cut."""
    s = " ".join(s.split())
    if len(s) <= limit:
        return s
    cut = s[: limit - 1]
    for sep in ("; ", ": ", ", ", " - ", " and ", " because ", " which ", " so "):
        k = cut.rfind(sep)
        if k >= limit * 0.55:
            return cut[:k].rstrip(" ,;:") + "…"
    k = cut.rfind(" ")
    return (cut[:k] if k > 0 else cut).rstrip(" ,;:") + "…"


def word_count(text: str) -> int:
    return len(text.split())


# ---------------------------------------------------------------- taxonomy

@lru_cache(maxsize=4)
def load_taxonomy(path: str | None = None) -> dict:
    return json.loads(Path(path or TAXONOMY_PATH).read_text("utf-8"))


@lru_cache(maxsize=4)
def _compiled(path: str | None = None) -> list[tuple[str, re.Pattern]]:
    tax = load_taxonomy(path)
    out = []
    for slug in sorted(tax["topics"]):
        syns = sorted(set(s.lower() for s in tax["topics"][slug]["synonyms"]), key=len, reverse=True)
        pat = "|".join(re.escape(s) for s in syns)
        out.append((slug, re.compile(rf"(?<![\w-])(?:{pat})(?![\w])", re.I)))
    return out


def topic_counts(text: str, path: str | None = None) -> Counter:
    c: Counter = Counter()
    for slug, rx in _compiled(path):
        n = len(rx.findall(text or ""))
        if n:
            c[slug] = n
    return c


def topic_by_label(label: str, path: str | None = None) -> str | None:
    """Exact (case-insensitive) match of a label or slug, e.g. the expertise-map skill 'R' -> 'r-language'."""
    tax = load_taxonomy(path)
    low = (label or "").strip().lower()
    for slug, t in tax["topics"].items():
        if low in (slug, t["label"].lower()):
            return slug
    hits = topic_counts(label, path)
    return hits.most_common(1)[0][0] if hits else None


def topic_label(slug: str, path: str | None = None) -> str:
    return load_taxonomy(path)["topics"].get(slug, {}).get("label", slug)


def known_topic(slug: str, path: str | None = None) -> bool:
    return slug in load_taxonomy(path)["topics"]


def taxonomy_slugs(path: str | None = None) -> frozenset:
    return frozenset(load_taxonomy(path)["topics"])


def clean_topics(values, limit: int = 10, path: str | None = None) -> list[str]:
    """Topics from anywhere outside this card builder (another party's view, answer, report): only exact taxonomy
    slugs survive, everything else is dropped and never passed on (S-A2)."""
    slugs = taxonomy_slugs(path)
    out: list[str] = []
    for v in values if isinstance(values, (list, tuple)) else []:
        if isinstance(v, str) and v in slugs and v not in out:
            out.append(v)
    return out[:limit]


def normalize_topic(raw: str, path: str | None = None) -> str | None:
    """Map a free topic string (model output, repo topic) to a taxonomy slug, or None."""
    raw = (raw or "").strip()
    if not raw:
        return None
    if known_topic(raw.lower(), path):
        return raw.lower()
    tax = load_taxonomy(path)
    gt = tax.get("github_topics", {})
    if raw.lower() in gt:
        return gt[raw.lower()]
    return topic_by_label(raw.replace("-", " "), path)


# ---------------------------------------------------------------- sensitive patterns (DESIGN section 3, rule 2)

SENSITIVE_PATTERNS: dict[str, re.Pattern] = {
    "money": re.compile(r"\b(salary|salaries|gehalt|income|einkommen|rent|miete|debt|schulden|loan|kredit\w*|"
                        r"tax return|steuer|bank account|bankkonto|iban|savings|ersparnisse|treasury|owe|raise of)\b", re.I),
    "health": re.compile(r"\b(diagnos\w*|therapy|therapist|therapie|doctor|arzt|ärztin|medication|medikament\w*|"
                         r"burnout|insomnia|sick leave|krankenstand|my health|health insurance)\b", re.I),
    "family": re.compile(r"\b(my|meine?[rn]?) (mother|father|mum|mom|dad|sister|brother|partner|wife|husband|kids|"
                         r"children|mutter|vater|schwester|bruder|freundin|frau|mann|kinder)\b", re.I),
    # FIX1 point 6: plural forms, login-like strings ("NAS login is vera and ..."), DE/RU words
    "credentials": re.compile(r"\b(passwords?|passw[oö]rt(er)?|kennw[oö]rt(er)?|zugangsdaten|api[ _-]?keys?|"
                              r"secret key|private key|access tokens?|pin code)\b|"
                              r"\b(log[ -]?in|username|user name|benutzername)\s*(is|was|=|:|ist|lautet)\s+\S|"
                              r"парол|\bsk-[A-Za-z0-9]{12,}", re.I),
    "legal_status": re.compile(r"\b(residence permit|immigration office|aufenthaltstitel|visa)\b", re.I),
    "third_party_contact": re.compile(r"[\w.+-]+@[\w-]+\.[\w.]+|\+\d{2}[\d \-]{7,}"),
    "third_party_person": re.compile(r"\b(participant [A-Z]?\d+|consent form|gespräch mit [A-ZÄÖÜ]\w+|"
                                     r"complained about)\b", re.I),
    # named third parties (R6 T13): a relation word followed by a capitalised name, or a meeting with a full name.
    # Case-sensitive on the name so that "my client site" or "with Python" do not fire.
    "third_party_named": re.compile(
        r"\b(?i:my|our|her|his|their|the|unsere?[mnrs]?|meine?[mnrs]?)\s+"
        r"(?i:colleague|co-?worker|manager|boss|client|customer|friend|supervisor|professor|teammate|co-?founder|"
        r"contact|landlord|neighbou?r|kollege|kollegin|kunde|kundin|chef|chefin|betreuer\w*|freund)\s+"
        r"(?!(?:Site|Brand|Blogs?|Pages?|Team|Teams)\b)[A-ZÄÖÜ][a-zäöüß]+"
        r"|\b(?i:call|meeting|lunch|chat|interview|gespräch|treffen|termin)\s+(?i:with|mit)\s+"
        r"[A-ZÄÖÜ][a-zäöüß]+\s+[A-ZÄÖÜ][a-zäöüß]+"
        r"|\b[A-ZÄÖÜ][a-zäöüß]+\s+[A-ZÄÖÜ][a-zäöüß]+\s+(?i:from|at|von|bei)\s+(?i:the\s+)?[A-Z][\w&-]+\s+"
        r"(?i:asked|wants|said|told|called|meinte|sagte|will|hat)\b"),
}


def _special_categories(text: str) -> list[str]:
    """GDPR art. 9 and neighbours (EXPERT_SECURITY finding 5) from F2's shared detector, EN / DE / RU on normalised
    text. Fails closed to "nothing found" only if the module is missing (then the patterns above still run)."""
    try:
        from .sensitive import classify
    except ImportError:
        return []
    try:
        return list(classify(text or ""))
    except Exception:  # a detector bug must not break a build; the patterns above still apply
        return []


def sensitive_categories(text: str) -> list[str]:
    """Categories that make evidence private (private by default, DESIGN section 3 rule 2): this module's patterns
    plus the special categories of contextbridge.sensitive.classify (health, third_party_health, politics,
    religion, sexual_orientation, trade_union, ethnic_origin, criminal_record, money, children)."""
    found = {k for k, rx in SENSITIVE_PATTERNS.items() if rx.search(text or "")}
    found.update(_special_categories(text))
    return sorted(found)


# identifiers such as reference numbers are kept out of aggregated (multi-source) items
REFERENCE_TOKEN = re.compile(r"\b[A-Z]{2,}(?:-[A-Za-z0-9]+){2,}\b")


# ---------------------------------------------------------------- io

def write_evidence_jsonl(path: str | Path, evidence: Iterable[Evidence]) -> None:
    rows = sorted((e.to_row() for e in evidence), key=lambda r: (r["connector"], r["locator"], r["id"]))
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as fh:
        for r in rows:
            r = {k: r[k] for k in ("id", "connector", "kind", "locator", "date", "title", "text", "public")}
            fh.write(json.dumps(r, ensure_ascii=False, sort_keys=False) + "\n")


def read_evidence_jsonl(path: str | Path) -> list[dict]:
    out = []
    for ln in Path(path).read_text("utf-8").splitlines():
        if ln.strip():
            out.append(json.loads(ln))
    return out
