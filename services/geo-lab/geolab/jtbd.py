"""Jobs-to-be-done and intents for an offer (owner: B3).

derive_jobs(offer, llm=None, keyword_source=None) -> jobs (DESIGN section 5, jobs.json)

Each job: level (big|core|small|micro: our naming of Misha's four levels), statement
("When ..., I want ..., so I can ..."), situation, constraints (strings prefixed budget:/features:/time:/place:),
journey_stage (awareness|consideration|decision), expected_alternatives (strings prefixed "direct:"/"indirect:")
plus a structured copy in `alternatives` {"direct": [...], "indirect": [...]}.
3 or 4 intents with equal weights, or weights from keyword demand when a keyword source is given.
One model call at most; llm=None uses templates per category.
"""
from __future__ import annotations

import re

LEVELS = ("big", "core", "small", "micro")
STAGES = ("awareness", "consideration", "decision")
CONSTRAINT_KINDS = ("budget", "features", "time", "place")

# ---------------------------------------------------------------- templates (rules mode)

TEMPLATES = {
    "coworking": {
        "jobs": [
            ("big", "When I work remotely or freelance in {city}, I want a reliable place to work outside my flat, "
                    "so I can stay focused and keep work and home apart.",
             "works from home or cafés, gets distracted, occasionally needs a professional setting",
             ["budget: low monthly spend, no long contract", "features: stable Wi-Fi, ergonomic desk",
              "time: several days a month", "place: {city}, reachable by public transport"], "awareness"),
            ("core", "When I need a desk for a single day in {city}, I want a coworking day pass for up to 30 euros with "
                     "fast Wi-Fi and a quiet zone, so I can work productively without a monthly membership.",
             "in town for a few days or tired of the home office; wants to drop in without commitment",
             ["budget: up to 30 EUR per day", "features: fast Wi-Fi, quiet zone, coffee included",
              "time: today or this week, drop-in", "place: central {city}, near an U-Bahn station"], "consideration"),
            ("small", "When I have video calls during my workday, I want a phone booth or a small meeting room I can book "
                      "by the hour, so I can talk without disturbing others.",
             "has client calls or interviews on the day",
             ["budget: room by the hour at a moderate price", "features: phone booth or meeting room, good sound",
              "time: one or two hours on a given day", "place: same location as the desk"], "consideration"),
            ("micro", "When I have picked a coworking space in {city}, I want to know the day-pass price, opening hours "
                      "and whether I can book online, so I can just turn up and start working.",
             "has a shortlist and is about to go",
             ["budget: exact price known in advance", "features: online booking, opening hours",
              "time: next morning", "place: exact address in {city}"], "decision"),
        ],
        "direct": ["other coworking spaces in {city} with day passes"],
        "indirect": ["cafés with Wi-Fi", "public libraries and university libraries", "home office",
                     "hotel lobbies and business lounges", "hourly office rentals"],
        "intents": [
            ("Find a coworking day pass", "Looking for a place to work for one day in {city} within a budget", ["j1", "j2"], "consideration"),
            ("Compare day-pass options and prices", "Choosing between coworking spaces by price, location and amenities", ["j2", "j4"], "decision"),
            ("Room for calls and meetings", "Needs a quiet room or phone booth for calls during the day", ["j3"], "consideration"),
            ("Alternatives to working from a café", "Wants a better place to work than home or a café", ["j1"], "awareness"),
        ],
    },
    "student_club": {
        "jobs": [
            ("big", "When I study in {city} and care about {topic}, I want to build practical skills and a network beyond "
                    "my lectures, so I can get internships, jobs or start my own project.",
             "student in {city}, courses are theoretical, few contacts in the {topic} scene",
             ["budget: free or a small membership fee", "features: hands-on projects, people from several universities",
              "time: alongside studies, evenings", "place: {city}"], "awareness"),
            ("core", "When I am a student interested in {topic} in {city}, I want a student community with regular "
                     "workshops, talks and hackathons that is free or cheap and runs in English, so I can learn by doing "
                     "together with peers.",
             "looking for a club or community to join this semester",
             ["budget: free or under 30 EUR per semester", "features: workshops, hackathons, English-speaking",
              "time: this semester, evening events", "place: {city}, open to students of all universities"], "consideration"),
            ("small", "When I want to go to a {topic} event this month in {city}, I want to find a meetup, talk or "
                      "hackathon for students, so I can meet people and learn something concrete.",
             "has a free evening or weekend and wants a good event",
             ["budget: free entry", "features: beginner-friendly, students welcome",
              "time: this month, evenings or weekend", "place: {city}"], "consideration"),
            ("micro", "When I have found a student {topic} club in {city}, I want to know how to join, what it costs "
                      "and when the next event is, so I can show up.",
             "about to join or attend for the first time",
             ["budget: membership fee known", "features: sign-up process, event calendar",
              "time: next event date", "place: event location in {city}"], "decision"),
        ],
        "direct": ["other student {topic} clubs and associations in {city}"],
        "indirect": ["university courses and lecture series", "public {topic} meetups", "online courses",
                     "hackathons run by companies", "student consulting clubs", "tech conferences"],
        "intents": [
            ("Find a student {topic} community", "Looking for a club or community to learn {topic} with peers in {city}", ["j1", "j2"], "awareness"),
            ("Find {topic} events and hackathons", "Looking for concrete events, workshops or hackathons in {city}", ["j3"], "consideration"),
            ("Build skills and network for a career", "Wants hands-on experience and contacts that lead to internships or jobs", ["j1"], "consideration"),
            ("Join and take part", "Wants to know how to join, what it costs and when the next event is", ["j4"], "decision"),
        ],
    },
    "generic": {
        "jobs": [
            ("big", "When I need {category} in {city}, I want to find a provider I can trust, so I can solve my problem without wasting time.",
             "first time looking for this kind of service in {city}",
             ["budget: reasonable, transparent price", "features: good reviews, clear offer",
              "time: within the next weeks", "place: {city}"], "awareness"),
            ("core", "When I compare {category} options in {city}, I want clear prices, what is included and how to book, "
                     "so I can choose the best value.",
             "has a shortlist of options",
             ["budget: within my budget", "features: what is included", "time: soon", "place: {city}, easy to reach"], "consideration"),
            ("small", "When I have a specific need, I want a provider in {city} that offers exactly that feature, so I do not pay for things I do not use.",
             "one concrete requirement decides",
             ["budget: pay only for what I need", "features: the one feature I need", "time: when I need it", "place: {city}"], "consideration"),
            ("micro", "When I have chosen a provider, I want to know price, opening hours and how to book, so I can act now.",
             "ready to book",
             ["budget: exact price", "features: booking", "time: now", "place: exact address in {city}"], "decision"),
        ],
        "direct": ["other providers of {category} in {city}"],
        "indirect": ["doing it yourself", "online alternatives", "doing nothing for now"],
        "intents": [
            ("Find a provider", "Looking for {category} in {city}", ["j1"], "awareness"),
            ("Compare options and prices", "Comparing providers by price and what is included", ["j2", "j3"], "consideration"),
            ("Book or buy", "Ready to choose and book", ["j4"], "decision"),
        ],
    },
}


def _fmt(s: str, ctx: dict) -> str:
    out = s
    for k, v in ctx.items():
        out = out.replace("{" + k + "}", v)
    return re.sub(r"\s+", " ", out).strip()


def _context(offer: dict) -> dict:
    city = (offer.get("market") or {}).get("city") or "the city"
    topic = offer.get("topic") or ""
    if not topic:
        txt = (offer.get("category", "") + " " + offer.get("positioning", "") + " " + offer.get("name", "")).lower()
        topic = "AI" if re.search(r"\b(ai|ki|artificial intelligence)\b", txt) else "tech"
    return {"city": city, "topic": topic, "category": offer.get("category") or "this service"}


def _template_key(offer: dict) -> str:
    key = offer.get("category_key") or ""
    if key in TEMPLATES:
        return key
    cat = (offer.get("category") or "").lower()
    if "cowork" in cat:
        return "coworking"
    if "club" in cat or "student" in cat or "association" in cat:
        return "student_club"
    return "generic"


def rules_jobs(offer: dict) -> dict:
    t = TEMPLATES[_template_key(offer)]
    ctx = _context(offer)
    direct = [_fmt(x, ctx) for x in t["direct"]]
    indirect = [_fmt(x, ctx) for x in t["indirect"]]
    jobs = []
    for i, (level, stmt, situation, cons, stage) in enumerate(t["jobs"], start=1):
        jobs.append({"id": f"j{i}", "level": level, "statement": _fmt(stmt, ctx), "situation": _fmt(situation, ctx),
                     "constraints": [_fmt(c, ctx) for c in cons], "journey_stage": stage,
                     "expected_alternatives": [f"direct: {d}" for d in direct] + [f"indirect: {x}" for x in indirect],
                     "alternatives": {"direct": direct, "indirect": indirect}})
    intents = []
    for i, (name, desc, job_ids, stage) in enumerate(t["intents"], start=1):
        intents.append({"id": f"i{i}", "name": _fmt(name, ctx), "description": _fmt(desc, ctx), "job_ids": job_ids,
                        "journey_stage": stage, "weight": 0.0, "weight_source": "equal"})
    _equal_weights(intents)
    return {"jobs": jobs, "intents": intents, "derived_by": "rules", "keyword_source": "none"}


def _equal_weights(intents: list) -> None:
    n = len(intents) or 1
    for it in intents:
        it["weight"] = round(1.0 / n, 4)
        it["weight_source"] = "equal"


# ---------------------------------------------------------------- model mode

LLM_SCHEMA = ('{"jobs":[{"level":"big|core|small|micro","statement":"When ..., I want ..., so I can ...","situation":"",'
              '"constraints":["budget: ...","features: ...","time: ...","place: ..."],'
              '"journey_stage":"awareness|consideration|decision","alternatives":{"direct":[""],"indirect":[""]}}],'
              '"intents":[{"name":"","description":"","job_levels":["core"],"journey_stage":""}]}')


def _llm_prompt(offer: dict) -> str:
    o = {k: offer.get(k) for k in ("name", "category", "market", "market_label", "languages", "audience", "positioning", "topic")}
    o["claims"] = [{"kind": c.get("kind"), "text": c.get("text")} for c in (offer.get("claims") or [])[:10]]
    if offer.get("focus"):
        o["focus"] = offer["focus"]
    from . import safety  # P2: page-derived offer fields go in as a JSON data block
    return ("You design a jobs-to-be-done analysis for a market study of how AI assistants recommend local offers. "
            "Think about the buyer, not the brand. The offer is in field offer (taken from its web page).\n"
            + safety.DATA_RULE + "\n" + safety.data_block("offer", o) + "\n\n"
            + ("The offer under study is specifically the one in offer.focus. The core, small and micro jobs are about "
               "buying this kind of offer; the big job may be broader.\n\n" if offer.get("focus") else "") +
            "Write exactly 4 jobs, one per level: big (life goal behind the purchase), core (the main job this kind of offer "
            "is hired for), small (a narrower, concrete need), micro (a last step before buying, e.g. price, booking, next date).\n"
            "Each job: a statement 'When <situation>, I want <progress>, so I can <outcome>' in English; the situation; "
            "constraints as four strings starting with 'budget:', 'features:', 'time:', 'place:' with realistic concrete values "
            "for this market (currency EUR, the real city); the decision-journey stage (awareness, consideration or decision); "
            "expected alternatives the buyer considers: direct (same kind of offer from others, described generically) and "
            "indirect (other ways to get the job done).\n"
            "Then 3 or 4 intents (what buyers ask AI assistants about), each linked to job levels.\n"
            "Important: jobs belong to the buyer, not to this offer. Use the offer only to know the category, the market "
            "and the buyer segments; do not turn the offer's own programme names or unique features (its level tests, "
            "roadmaps, product names) into jobs or constraints. If there are two buyer segments (e.g. students and "
            "companies), write the big, core and micro jobs for the main segment; one small job or one intent may cover "
            "the second segment.\n"
            "Do not use brand names of competitors, do not use names of people.")


def _json(x) -> str:
    import json
    return json.dumps(x, ensure_ascii=False)


def _clean_constraints(cons) -> list[str]:
    out = []
    for c in cons or []:
        if not isinstance(c, str) or not c.strip():
            continue
        c = c.strip()
        kind = c.split(":", 1)[0].strip().lower()
        if kind in CONSTRAINT_KINDS:
            out.append(f"{kind}: {c.split(':', 1)[1].strip()}")
        else:
            out.append(c)
    return out


def from_llm(data: dict, fallback: dict) -> dict | None:
    if not isinstance(data, dict):
        return None
    raw_jobs = [j for j in data.get("jobs") or [] if isinstance(j, dict) and j.get("statement")]
    if len(raw_jobs) < 3:
        return None
    jobs, level_to_id = [], {}
    for i, j in enumerate(raw_jobs[:4], start=1):
        level = j.get("level") if j.get("level") in LEVELS else LEVELS[min(i - 1, 3)]
        stage = j.get("journey_stage") if j.get("journey_stage") in STAGES else "consideration"
        alts = j.get("alternatives") if isinstance(j.get("alternatives"), dict) else {}
        direct = [str(x) for x in alts.get("direct") or [] if x][:4]
        indirect = [str(x) for x in alts.get("indirect") or [] if x][:6]
        jid = f"j{i}"
        level_to_id.setdefault(level, jid)
        cons = _clean_constraints(j.get("constraints"))
        if not cons:
            cons = fallback["jobs"][min(i - 1, len(fallback["jobs"]) - 1)]["constraints"]
        jobs.append({"id": jid, "level": level, "statement": str(j["statement"]).strip(), "situation": str(j.get("situation") or ""),
                     "constraints": cons, "journey_stage": stage,
                     "expected_alternatives": [f"direct: {d}" for d in direct] + [f"indirect: {x}" for x in indirect],
                     "alternatives": {"direct": direct, "indirect": indirect}})
    intents = []
    for i, it in enumerate([x for x in data.get("intents") or [] if isinstance(x, dict) and x.get("name")][:4], start=1):
        jids = [level_to_id[l] for l in it.get("job_levels") or [] if l in level_to_id] or [jobs[min(1, len(jobs) - 1)]["id"]]
        stage = it.get("journey_stage") if it.get("journey_stage") in STAGES else "consideration"
        intents.append({"id": f"i{i}", "name": str(it["name"]), "description": str(it.get("description") or ""),
                        "job_ids": jids, "journey_stage": stage, "weight": 0.0, "weight_source": "equal"})
    if len(intents) < 3:
        return None
    _equal_weights(intents)
    return {"jobs": jobs, "intents": intents, "derived_by": "llm", "keyword_source": "none"}


# ---------------------------------------------------------------- keyword demand

# German query words -> English words of the intent names (keyword exports for Vienna are mostly German)
SYNONYMS = {"tagespass": "day pass", "tageskarte": "day pass", "günstig": "price prices compare", "preis": "price prices",
            "kosten": "price prices", "vergleich": "compare", "meetingraum": "room meetings calls",
            "besprechungsraum": "room meetings calls", "telefon": "calls", "stundenweise": "room meetings",
            "café": "café working alternatives", "kaffeehaus": "café working alternatives", "alternativ": "alternatives",
            "hackathon": "events hackathons", "workshop": "events", "veranstaltung": "events", "event": "events",
            "mitglied": "join", "beitreten": "join", "club": "community", "verein": "community", "community": "community",
            "karriere": "career", "praktikum": "career network", "netzwerk": "network", "networking": "network",
            "day": "day", "pass": "pass", "cheap": "price prices", "price": "price prices"}
STOP = {"the", "and", "for", "with", "from", "wien", "vienna", "coworking", "student", "students", "studenten", "find", "this"}

def apply_keywords(jobs: dict, offer: dict, keyword_source) -> dict:
    """Weights of intents from keyword demand: each question goes to the intent whose words overlap most."""
    ctx = _context(offer)
    topic = (offer.get("category") or ctx["topic"])
    try:
        qs = keyword_source.questions(topic, (offer.get("market") or {}).get("city", ""))
    except Exception as e:
        jobs["keyword_error"] = str(e)[:200]
        return jobs
    name = getattr(keyword_source, "name", "fixture")
    jobs["keyword_source"] = name if name in ("fixture", "ahrefs", "semrush") else "fixture"
    if not qs:
        return jobs
    def tok(s):
        words = set(re.findall(r"[a-zäöüß]{3,}", s.lower()))
        for w in list(words):
            for de, en in SYNONYMS.items():
                if de in w:
                    words |= set(en.split())
        return words - STOP
    intent_toks = [tok(it["name"] + " " + it["description"]) for it in jobs["intents"]]
    vol = [0.0] * len(jobs["intents"])
    examples = [[] for _ in jobs["intents"]]
    for q in qs:
        qt = tok(q.get("text", ""))
        overlaps = [len(qt & t) for t in intent_toks]
        best = max(range(len(overlaps)), key=lambda i: overlaps[i])
        if overlaps[best] == 0:
            continue
        vol[best] += float(q.get("volume") or 0)
        examples[best].append(q.get("text", ""))
    total = sum(vol)
    if total <= 0:
        return jobs
    for it, v, ex in zip(jobs["intents"], vol, examples):
        # smoothing: an intent without matched demand keeps a floor of 5% so it is still measured
        it["weight"] = round(max(v / total, 0.05), 4)
        it["weight_source"] = "keywords"
        it["keyword_examples"] = ex[:5]
        it["keyword_volume"] = v
    s = sum(it["weight"] for it in jobs["intents"])
    for it in jobs["intents"]:
        it["weight"] = round(it["weight"] / s, 4)
    return jobs


def derive_jobs(offer: dict, llm=None, keyword_source=None) -> dict:
    from .recognise import llm_callable
    llm = llm_callable(llm)
    base = rules_jobs(offer)
    out = base
    if llm is not None:
        try:
            got = from_llm(llm("jobs", _llm_prompt(offer), LLM_SCHEMA), base)
            if got:
                out = got
            else:
                out["llm_error"] = "model output did not fit the jobs shape; templates used"
        except Exception as e:
            out["llm_error"] = f"{type(e).__name__}: {e}"[:200]
    if keyword_source is not None:
        out = apply_keywords(out, offer, keyword_source)
    return out
