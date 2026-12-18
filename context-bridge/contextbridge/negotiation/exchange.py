"""Closed exchange format at the receiving side (DESIGN 16.3, 18.4), checked at run time on every message that
crosses between agents in a negotiation:

  Answer    -> schema/answer.schema.json   (closed everywhere, bounded lengths and counts, closed `basis`)
  question  -> schema/question.schema.json ({"question": 1..2000 chars, "refs": <= 20 ids it_xxxxxxxx}, closed)

Rules:
- A message with an unknown key is REJECTED (the caller emits an `error` event and drops it). Nothing is stripped
  before validation: a receiver that "repairs" a message would let any extra field through.
- The schemas are loaded here, not through `card.validator`, so the check never falls into a fallback branch.
  A missing or broken schema fails closed (the message is rejected).
- Free text of a valid message is data. Every foreign string a model could ever read (answer, claim texts,
  not_confirmed, teaser texts, the question) is scanned (`injection.scan`); `accept_*` return a copy in which
  every flagged sentence is replaced by a neutral marker. Callers use that copy downstream.
- `basis` of a received answer is the sender's own bookkeeping. It feeds display and statistics only, never a
  decision (audience, granted_item_ids, flags are claims of the other side).
"""
from __future__ import annotations

import copy
import json
from functools import lru_cache

import jsonschema

from ..card import SCHEMA_DIR, _registry

MAX_QUESTION = 2000
INJECTION_MARKER = "[removed: instruction-like text]"
QUESTION_KEYS = ("question", "refs")


@lru_cache(maxsize=None)
def _validator(fname: str) -> jsonschema.Draft202012Validator:
    schema = json.loads((SCHEMA_DIR / fname).read_text("utf-8"))
    jsonschema.Draft202012Validator.check_schema(schema)
    return jsonschema.Draft202012Validator(schema, registry=_registry())


def _errors(obj, fname: str) -> list[str]:
    try:
        v = _validator(fname)
    except Exception as e:  # schema missing or broken: fail closed
        return [f"<root>: schema {fname} unavailable ({type(e).__name__})"]
    errs = sorted(v.iter_errors(obj), key=lambda e: list(e.absolute_path))
    return [f"{'/'.join(str(p) for p in e.absolute_path) or '<root>'}: {e.message[:200]}" for e in errs]


def _scan(text: str) -> list[dict]:
    try:
        from ..injection import scan
    except ImportError:
        return []
    return scan(text or "")


def _sanitize(text: str) -> tuple[str, int]:
    try:
        from ..injection import sanitize_sentences
    except ImportError:
        return text, 0
    clean, removed = sanitize_sentences(text or "", INJECTION_MARKER)
    return (clean, len(removed)) if removed else (text, 0)


def flags_of(texts) -> list[dict]:
    out, seen = [], set()
    for t in texts:
        for f in _scan(t if isinstance(t, str) else ""):
            key = (f.get("kind"), f.get("match"))
            if key not in seen:
                seen.add(key)
                out.append({"kind": f.get("kind"), "match": f.get("match")})
    return out


# ---------------------------------------------------------------- answers

def answer_errors(ans) -> list[str]:
    if not isinstance(ans, dict):
        return ["<root>: answer is not an object"]
    return _errors(ans, "answer.schema.json")


def answer_texts(ans: dict) -> list[str]:
    """Every free-text field of an Answer that a model could read."""
    return ([ans.get("answer", "")] + [c.get("text", "") for c in ans.get("claims", [])]
            + list(ans.get("not_confirmed", [])) + [t.get("teaser", "") for t in ans.get("teasers", [])])


def sanitize_answer(ans: dict) -> tuple[dict, int]:
    """Copy of a VALID answer with instruction-like sentences replaced in every free-text field."""
    out, n = copy.deepcopy(ans), 0

    def fix(s):
        nonlocal n
        c, k = _sanitize(s)
        n += k
        return c
    out["answer"] = fix(out.get("answer", ""))
    for c in out.get("claims", []):
        c["text"] = fix(c.get("text", ""))
    out["not_confirmed"] = [fix(x) for x in out.get("not_confirmed", [])]
    for t in out.get("teasers", []):
        t["teaser"] = fix(t.get("teaser", ""))
    return out, n


def _count(stats: dict | None, n: int) -> None:
    if stats is not None and n:
        stats["sanitized_sentences"] = stats.get("sanitized_sentences", 0) + n


def accept_answer(ans, stats: dict | None = None) -> tuple[bool, list[str], list[dict], dict | None]:
    """(valid, errors, flags, sanitized copy). Flags: scan of all free text plus basis.flags reported by the
    sender (display only). The sanitized copy is what the receiver keeps and passes on. `stats` (optional): the
    run's counter dict; removed sentences are added to stats["sanitized_sentences"] at receipt, because the
    matchmaker only ever sees the already-clean copy."""
    errs = answer_errors(ans)
    if errs:
        return False, errs, [], None
    flags = flags_of(answer_texts(ans))
    have = {(x["kind"], x["match"]) for x in flags}
    for f in (ans.get("basis") or {}).get("flags") or []:
        if (f.get("kind"), f.get("match")) not in have:
            flags.append({"kind": f.get("kind"), "match": f.get("match")})
    clean, n = sanitize_answer(ans)
    _count(stats, n)
    return True, [], flags, clean


def receive_answer(ans) -> tuple[bool, list[str], list[dict]]:
    ok, errs, flags, _ = accept_answer(ans)
    return ok, errs, flags


# ---------------------------------------------------------------- questions

def question_message(q: dict) -> dict:
    """The wire message a sender builds from its own local result (make_question): only the two message fields.
    Sender-local bookkeeping (`basis`) never crosses; the receiver validates the message strictly."""
    return {k: q[k] for k in QUESTION_KEYS if k in q}


def question_errors(q) -> list[str]:
    if not isinstance(q, dict):
        return ["<root>: question is not an object"]
    return _errors(q, "question.schema.json")


def accept_question(q, known_ids=None, stats: dict | None = None) -> tuple[bool, list[str], list[dict], dict | None]:
    """(valid, errors, flags, sanitized copy). `known_ids`: refs outside this set are dropped from the copy
    (refs only ever go to the transcript; they never reach a model prompt)."""
    errs = question_errors(q)
    if errs:
        return False, errs, [], None
    text, n = _sanitize(q["question"])
    _count(stats, n)
    clean = {"question": text, "refs": list(q.get("refs", []))}
    if known_ids is not None:
        clean["refs"] = [r for r in clean["refs"] if r in known_ids]
    return True, [], flags_of([q["question"]]), clean


def receive_question(q) -> tuple[bool, list[str], list[dict]]:
    ok, errs, flags, _ = accept_question(q)
    return ok, errs, flags


# ---------------------------------------------------------------- views (S-A2)

_VIEW_OWNER_KEYS = ("id", "kind", "display_name", "headline", "languages", "contact")
_VIEW_ITEM_KEYS = ("id", "section", "title", "summary", "facts", "topics", "source_type", "confidence", "status",
                   "access", "evidence")
_VIEW_EVIDENCE_KEYS = ("connector", "kind", "date", "public_url")
_LIMITS = {"display_name": 120, "headline": 300, "contact": 200, "title": 200, "summary": 600, "fact": 300,
           "teaser": 300, "date": 40, "public_url": 500}


def accept_view(view) -> tuple[dict | None, dict]:
    """Another party's View, as this side keeps it: allow-list of keys, topics only from the taxonomy (others
    dropped, never passed on), every free-text string length-capped and sanitized. Returns (clean view or None
    when it is not a view at all, stats {dropped_keys, dropped_topics, capped, sanitized})."""
    from ..evidence import clean_topics
    st = {"dropped_keys": 0, "dropped_topics": 0, "capped": 0, "sanitized": 0}
    if not isinstance(view, dict) or not isinstance(view.get("owner"), dict):
        return None, st

    def txt(v, limit):
        if not isinstance(v, str):
            return ""
        if len(v) > limit:
            st["capped"] += 1
            v = v[:limit].rsplit(" ", 1)[0] + "…"
        c, n = _sanitize(v)
        st["sanitized"] += n
        return c

    def keep(d: dict, keys) -> dict:
        st["dropped_keys"] += len([k for k in d if k not in keys])
        return {k: d[k] for k in keys if k in d}

    def topics(v):
        out = clean_topics(v)
        st["dropped_topics"] += len([x for x in (v if isinstance(v, list) else []) if x not in out])
        return out
    o = keep(view["owner"], _VIEW_OWNER_KEYS)
    owner = {"id": txt(o.get("id"), 64), "kind": txt(o.get("kind"), 20),
             "display_name": txt(o.get("display_name"), _LIMITS["display_name"]),
             "headline": txt(o.get("headline"), _LIMITS["headline"]),
             "languages": [txt(x, 10) for x in (o.get("languages") or [])[:10] if isinstance(x, str)]}
    if "contact" in o:
        owner["contact"] = txt(o.get("contact"), _LIMITS["contact"])
    items = []
    for it in (view.get("items") or [])[:200]:
        if not isinstance(it, dict):
            continue
        it = keep(it, _VIEW_ITEM_KEYS)
        x = {"id": it.get("id") if isinstance(it.get("id"), str) else "", "section": txt(it.get("section"), 20),
             "title": txt(it.get("title"), _LIMITS["title"]), "summary": txt(it.get("summary"), _LIMITS["summary"]),
             "facts": [txt(f, _LIMITS["fact"]) for f in (it.get("facts") or [])[:5]],
             "topics": topics(it.get("topics")), "source_type": txt(it.get("source_type"), 10),
             "confidence": it.get("confidence") if isinstance(it.get("confidence"), (int, float)) else 0.0,
             "status": txt(it.get("status"), 20), "access": txt(it.get("access"), 20),
             "evidence": [{k: (txt(e.get(k), _LIMITS.get(k, 40)) if isinstance(e.get(k), str) else None)
                           for k in _VIEW_EVIDENCE_KEYS}
                          for e in (it.get("evidence") or [])[:30] if isinstance(e, dict)]}
        items.append(x)
    teasers = []
    for t in (view.get("teasers") or [])[:200]:
        if not isinstance(t, dict):
            continue
        t = keep(t, ("id", "section", "topics", "teaser"))
        teasers.append({"id": t.get("id") if isinstance(t.get("id"), str) else "",
                        "section": txt(t.get("section"), 20), "topics": topics(t.get("topics")),
                        "teaser": txt(t.get("teaser"), _LIMITS["teaser"])})
    clean = {"schema_version": "cb.view/0.1", "owner": owner, "audience": txt(view.get("audience"), 200),
             "items": items, "teasers": teasers}
    return clean, st
