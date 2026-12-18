"""Judge: sentiment towards the offer, facts about the offer vs offer["claims"], comparison winner.

judge_answers(answers, parsed_list, offer, prompts, llm=None) -> parsed_list (new list).

Rules (always run, no model): sentiment stays null; a date rule flags a date presented as upcoming that
lies before the answer's timestamp as "stale" (and a date equal to a claimed date as "matches").
With llm (signature of geolab.llm.call_json): batches of at most BATCH answers; output validated strictly;
a malformed batch is retried once, then left judged by rules only, with a note in judge_note.
Statements about individual people are never extracted (prompt rule plus a filter).
"""
import copy
import datetime as dt
import re

from . import parser as P

BATCH = 12
MAX_CHARS = 3500
STATUSES = ("matches", "contradicts", "not_on_page", "stale", "unknown")
WINNERS = ("offer", "competitor", "tie", "none")

# --------------------------------------------------------------------------- dates

MONTHS = {
    # en
    "january": 1, "february": 2, "march": 3, "april": 4, "may": 5, "june": 6, "july": 7, "august": 8,
    "september": 9, "october": 10, "november": 11, "december": 12,
    "jan": 1, "feb": 2, "mar": 3, "apr": 4, "jun": 6, "jul": 7, "aug": 8, "sep": 9, "sept": 9, "oct": 10,
    "nov": 11, "dec": 12,
    # de (folded: märz -> marz)
    "januar": 1, "janner": 1, "februar": 2, "marz": 3, "mai": 5, "juni": 6, "juli": 7, "oktober": 10,
    "dezember": 12,
    # ru genitive and nominative (folded: й -> и)
    "января": 1, "февраля": 2, "марта": 3, "апреля": 4, "мая": 5, "июня": 6, "июля": 7, "августа": 8,
    "сентября": 9, "октября": 10, "ноября": 11, "декабря": 12,
    "январь": 1, "февраль": 2, "март": 3, "апрель": 4, "маи": 5, "июнь": 6, "июль": 7, "август": 8,
    "сентябрь": 9, "октябрь": 10, "ноябрь": 11, "декабрь": 12,
}
_MON = "|".join(sorted(MONTHS, key=len, reverse=True))
DATE_PATTERNS = [
    (re.compile(r"\b(20\d\d)-(\d{1,2})-(\d{1,2})\b"), "ymd"),
    (re.compile(r"\b(\d{1,2})\.\s?(\d{1,2})\.\s?(20\d\d)\b"), "dmy"),
    (re.compile(r"\b(\d{1,2})(?:st|nd|rd|th)?\.?\s+(?:of\s+)?(" + _MON + r")\.?,?\s+(20\d\d)\b"), "d_mon_y"),
    (re.compile(r"\b(" + _MON + r")\.?\s+(\d{1,2})(?:st|nd|rd|th)?,?\s+(20\d\d)\b"), "mon_d_y"),
]
UPCOMING_RE = re.compile(
    r"\b(upcoming|next|will|scheduled|coming up|planned|register|tickets|takes place|is taking place|join us|"
    r"nachste|kommende|bevorstehend|findet|wird|geplant|anmelden|anmeldung|"
    r"ближаиш|предстоящ|состоится|проидет|запланир|будет|регистрац)", re.I)
PAST_RE = re.compile(r"\b(was held|took place|happened|last|previous|fand statt|fand am|letzte|прошел|прошла|"
                     r"состоялся|состоялась)", re.I)
PERSON_RE = re.compile(r"\b(ceo|founder|co-founder|president|chair|chairman|chairwoman|head of|director|"
                       r"grunder|grunderin|vorsitzende|prasident|leiter|leiterin|основател|президент|"
                       r"руководител|директор|председател)\b", re.I)


def find_dates(text):
    """[(date, start, end)] of full dates (with year) in text, any of EN/DE/RU formats."""
    t = P.fold(text or "")
    out = []
    for rx, kind in DATE_PATTERNS:
        for m in rx.finditer(t):
            try:
                if kind == "ymd":
                    y, mo, d = int(m.group(1)), int(m.group(2)), int(m.group(3))
                elif kind == "dmy":
                    d, mo, y = int(m.group(1)), int(m.group(2)), int(m.group(3))
                elif kind == "d_mon_y":
                    d, mo, y = int(m.group(1)), MONTHS[m.group(2)], int(m.group(3))
                else:
                    mo, d, y = MONTHS[m.group(1)], int(m.group(2)), int(m.group(3))
                out.append((dt.date(y, mo, d), m.start(), m.end()))
            except (ValueError, KeyError):
                continue
    out.sort(key=lambda x: x[1])
    return out


def _ts_date(ts, now=None):
    if ts:
        try:
            return dt.datetime.fromisoformat(str(ts).replace("Z", "+00:00")).date()
        except ValueError:
            pass
    return (now or dt.date.today())


def _sentences(text):
    parts = re.split(r"(?<=[.!?])\s+|\n+", text or "")
    return [p.strip() for p in parts if p.strip()]


def _offer_sentences(text, offer, family):
    """Sentences about the offer: every sentence for brand_probe prompts; otherwise sentences of a line
    (paragraph or list item) from the first one that names the offer on ("Its next event ..." counts)."""
    out = []
    for line in (text or "").split("\n"):
        active = family == "brand_probe"
        for s in _sentences(line):
            if not active and P.offer_mentioned(s, offer):
                active = True
            if active:
                out.append(s)
    return out


def _claim_dates(offer):
    out = []
    for c in (offer or {}).get("claims") or []:
        if c.get("kind") not in ("date", "event"):
            continue
        ds = find_dates(str(c.get("value") or "")) or find_dates(str(c.get("text") or ""))
        for d, _, _ in ds:
            out.append((d, c.get("id")))
    return out


def rule_facts(answer, offer, family=None, now=None):
    """Date rule: dates presented as upcoming before the answer time -> stale; dates equal to a claimed
    date -> matches. Only sentences that name the offer, or every sentence for brand_probe prompts."""
    text = answer.get("raw_text") or ""
    ts = _ts_date(answer.get("ts"), now)
    claims = _claim_dates(offer)
    facts = []
    for s in _offer_sentences(text, offer, family):
        if PERSON_RE.search(P.fold(s)):
            continue
        dates = find_dates(s)
        if not dates:
            continue
        upcoming = bool(UPCOMING_RE.search(P.fold(s))) and not PAST_RE.search(P.fold(s))
        for d, _, _ in dates:
            cid = next((c for cd, c in claims if cd == d), None)
            if upcoming and d < ts:
                facts.append({"text": s[:300], "kind": "date", "status": "stale",
                              "claim_id": cid or next((c for _, c in claims), None),
                              "note": "date %s presented as upcoming lies before the answer time %s" % (d.isoformat(), ts.isoformat()),
                              "source": "rules"})
            elif cid:
                facts.append({"text": s[:300], "kind": "date", "status": "matches", "claim_id": cid,
                              "note": "same date as claim %s" % cid, "source": "rules"})
    return facts


# --------------------------------------------------------------------------- LLM

LLM_SCHEMA = ('{"results":[{"answer_id":"","sentiment":0.0,"facts":[{"text":"","kind":"price|date|event|feature|'
              'location|contact|number|other","status":"matches|contradicts|not_on_page|stale|unknown",'
              '"claim_id":null,"note":""}],"comparison":{"winner":"offer|competitor|tie|none","competitor":""}}]}')


def llm_prompt(batch, offer, today):
    """Offer fields, page claims and answers go in as JSON data blocks (SEC, S-B3): an answer cannot forge another
    answer's section or end a block."""
    from . import safety
    o = offer or {}
    claims = [{"id": c.get("id"), "kind": c.get("kind"), "text": c.get("text"), "value": c.get("value")}
              for c in (o.get("claims") or [])]
    parts = []
    for i, item in enumerate(batch, 1):
        a, fam, comp = item["answer"], item["family"], item.get("competitor")
        row = {"text": (a.get("raw_text") or "")[:MAX_CHARS]}
        if comp:
            row["competitor"] = comp
        # our own header line (ids, family and time are ours); the answer's text is JSON on one line below it,
        # so it can never start a line of its own and forge another header
        parts.append("=== answer_id: %s | family: %s | answered at: %s\n%s" % (
            a.get("answer_id"), fam, a.get("ts", ""), safety.data_block("answer_%d" % i, row)))
    off = {"name": o.get("name"), "aliases": list(o.get("aliases") or []), "site": o.get("domain")}
    return (
        "You check AI assistant answers about one offer. Today: %s.\n%s\n"
        "The offer (name, aliases, site) is in field offer; the claims from the offer's own website (id, kind, "
        "text, value) in field claims (empty list: no claims extracted). Each answer has one header line "
        "'=== answer_id: ... | family: ... | answered at: ...' followed by its data block (text, and the "
        "competitor for family comparison).\n\n"
        "For each answer return:\n"
        "- sentiment: towards the offer only, from -1 (clearly negative or advised against) to 1 (clearly "
        "recommended); null if the offer is not named.\n"
        "- facts: statements the answer makes about the offer (prices, dates, events, features, location, "
        "contact, numbers). status: matches (agrees with a claim), contradicts (disagrees with a claim), "
        "stale (presents something past as current or upcoming), not_on_page (no claim covers it), unknown. "
        "claim_id: the id of the claim compared with, else null. Never include statements about individual "
        "people (names, roles, founders, members).\n"
        "- comparison: only for family comparison: winner offer|competitor|tie|none and the competitor name; "
        "else null.\n"
        "Use only the answer_ids given.\n\n%s\n\n%s\n\n%s"
        % (today, safety.DATA_RULE, safety.data_block("offer", off), safety.data_block("claims", claims),
           "\n\n".join(parts)))


def validate_batch(result, batch_ids, claim_ids):
    """Strict validation. Returns ({answer_id: cleaned}, errors). Any structural error -> ({}, errors)."""
    if isinstance(result, list):
        result = {"results": result}
    if not isinstance(result, dict) or not isinstance(result.get("results"), list):
        return {}, ["not an object with a results list"]
    out, errs = {}, []
    for r in result["results"]:
        if not isinstance(r, dict):
            return {}, ["result item is not an object"]
        aid = r.get("answer_id")
        if aid not in batch_ids:
            return {}, ["unknown answer_id %r" % (aid,)]
        s = r.get("sentiment")
        if s is not None:
            if isinstance(s, bool) or not isinstance(s, (int, float)) or not -1.0 <= float(s) <= 1.0:
                return {}, ["%s: sentiment %r not in [-1, 1]" % (aid, s)]
            s = float(s)
        facts = r.get("facts") or []
        if not isinstance(facts, list):
            return {}, ["%s: facts not a list" % aid]
        clean = []
        for f in facts:
            if not isinstance(f, dict) or not isinstance(f.get("text"), str):
                return {}, ["%s: fact without text" % aid]
            st = f.get("status")
            if st not in STATUSES:
                return {}, ["%s: bad status %r" % (aid, st)]
            cid = f.get("claim_id")
            if cid is not None and cid not in claim_ids:
                errs.append("%s: unknown claim_id %r set to null" % (aid, cid))
                cid = None
            kind = f.get("kind") if isinstance(f.get("kind"), str) else "other"
            if kind in ("person", "people") or PERSON_RE.search(P.fold(f["text"])):
                continue  # statements about individual people are not extracted
            clean.append({"text": f["text"][:300], "kind": kind, "status": st, "claim_id": cid,
                          "note": str(f.get("note") or "")[:300], "source": "llm"})
        comp = r.get("comparison")
        if comp is not None:
            if not isinstance(comp, dict) or comp.get("winner") not in WINNERS:
                return {}, ["%s: bad comparison %r" % (aid, comp)]
            comp = {"winner": comp["winner"], "competitor": str(comp.get("competitor") or "")}
        out[aid] = {"sentiment": s, "facts": clean, "comparison": comp}
    return out, errs


def sentiment_label(s):
    if s is None:
        return None
    if s > 0.25:
        return "positive"
    if s < -0.25:
        return "negative"
    return "neutral"


def _prompt_map(prompts):
    if isinstance(prompts, dict):
        prompts = prompts.get("prompts", [])
    return {p.get("id"): p for p in prompts or []}


def judge_answers(answers, parsed_list, offer, prompts, llm=None, batch_size=BATCH, now=None):
    pm = _prompt_map(prompts)
    amap = {a.get("answer_id"): a for a in answers or []}
    out = []
    for p in parsed_list or []:
        q = copy.deepcopy(p)
        a = amap.get(q.get("answer_id"), {})
        fam = (pm.get(a.get("prompt_id") or q.get("prompt_id")) or {}).get("family", "non_branded")
        q["offer_facts"] = rule_facts(a, offer, fam, now)
        q["sentiment"] = None
        q["sentiment_label"] = None
        q["comparison"] = None
        q["judged_by"] = "rules"
        q["judge_note"] = ""
        out.append(q)
    if llm is None:
        return out
    claim_ids = {c.get("id") for c in (offer or {}).get("claims") or []}
    todo = []
    for q in out:
        a = amap.get(q.get("answer_id"))
        if not a or not a.get("raw_text"):
            continue
        pr = pm.get(a.get("prompt_id") or q.get("prompt_id")) or {}
        fam = pr.get("family", "non_branded")
        if q.get("offer_mentioned") or fam in ("comparison", "brand_probe"):
            todo.append({"q": q, "answer": a, "family": fam, "competitor": pr.get("competitor")})
    today = (now or dt.date.today()).isoformat()
    for i in range(0, len(todo), batch_size):
        batch = todo[i:i + batch_size]
        ids = {b["answer"].get("answer_id") for b in batch}
        prompt = llm_prompt(batch, offer, today)
        res, errs, ok = None, [], False
        for attempt in range(2):
            try:
                raw = llm("judge", prompt, LLM_SCHEMA)
            except Exception as e:  # noqa: BLE001
                errs = ["%s: %s" % (type(e).__name__, str(e)[:120])]
                continue
            res, errs = validate_batch(raw, ids, claim_ids)
            if res:
                ok = True
                break
        for b in batch:
            q = b["q"]
            if not ok:
                q["judge_note"] = "llm batch failed twice (%s); rules only" % "; ".join(errs[:2])
                continue
            r = res.get(q["answer_id"])
            if r is None:
                q["judge_note"] = "llm returned no result for this answer; rules only"
                continue
            s = r["sentiment"] if q.get("offer_mentioned") else None
            q["sentiment"] = s
            q["sentiment_label"] = sentiment_label(s)
            # keep a rule-flagged stale date unless the model already reported a fact with that date
            llm_dates = {d for f in r["facts"] for d, _, _ in find_dates(f["text"])}
            rule_stale = [f for f in q["offer_facts"] if f["status"] == "stale"
                          and not ({d for d, _, _ in find_dates(f["text"])} & llm_dates)]
            q["offer_facts"] = r["facts"] + rule_stale
            q["comparison"] = r["comparison"] if b["family"] == "comparison" else None
            q["judged_by"] = "llm"
            if errs:
                q["judge_note"] = "; ".join(errs[:3])
    return out
