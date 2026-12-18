"""Buyer prompts (owner: B3).

generate_prompts(offer, jobs, llm=None, n_non_branded=8, n_comparison=2, n_probe=2, competitors=None) -> prompts

Three families: non_branded (no brand names at all; headline visibility metrics use only these),
comparison (offer vs a named competitor), brand_probe (what is X, what does it offer, price, next date).
Prompts are split across the market's languages (Vienna: de and en; language recorded per prompt), name the
city explicitly, carry the job constraints in the text, vary in length and style, and contain no personal data.
One model call at most; llm=None (or any prompt the model gets wrong) falls back to templates.
"""
from __future__ import annotations

import json
import re

from .recognise import CITY_FORMS, detect_language

SUPPORTED = ("en", "de")
TOPIC_DE = {"AI": "KI", "tech": "Tech", "data science": "Data Science", "design": "Design",
            "entrepreneurship": "Gründung", "software development": "Programmieren"}

# (intent index 1-based, text, constraints)
T = {
    "coworking": {
        "en": [
            (1, "Where can I get a coworking day pass in {city} for under €30? I need fast wifi and somewhere quiet to take calls.",
             ["budget: up to 30 EUR/day", "features: fast Wi-Fi, quiet area"]),
            (2, "I'm in {city} for a week on a work trip. Which coworking spaces sell single day passes, ideally close to an "
                "U-Bahn stop, and roughly what do they cost?", ["time: one week, single days", "place: near U-Bahn", "budget: price asked"]),
            (3, "coworking in {city} with a meeting room I can book by the hour?", ["features: meeting room by the hour"]),
            (4, "Working from cafés in {city} is getting old. Any good places where I can just pay for a day and work, "
                "no monthly contract?", ["budget: pay per day, no contract", "features: proper desk"]),
            (1, "cheapest decent coworking day pass in {city} right now?", ["budget: lowest price", "time: now"]),
            (2, "Can you compare a few coworking spaces in {city} that offer day passes: price, opening hours and whether "
                "coffee is included? Budget is about 25 euros.", ["budget: about 25 EUR/day", "features: coffee included, opening hours"]),
        ],
        "de": [
            (1, "Wo bekomme ich in {city} einen Coworking-Tagespass um max. 30 €? Brauche schnelles WLAN und einen ruhigen Platz.",
             ["budget: up to 30 EUR/day", "features: fast Wi-Fi, quiet area"]),
            (2, "Ich bin nächste Woche beruflich in {city}. Welche Coworking Spaces haben Tageskarten, am besten in der Nähe "
                "einer U-Bahn, und was kosten die ungefähr?", ["time: next week", "place: near U-Bahn", "budget: price asked"]),
            (3, "Coworking {city} mit Besprechungsraum, stundenweise buchbar?", ["features: meeting room by the hour"]),
            (4, "Gibt es in {city} gute Alternativen zum Arbeiten im Kaffeehaus, wo man ohne Vertrag einfach für einen Tag "
                "hingehen kann?", ["budget: no contract, pay per day", "features: proper desk"]),
            (1, "günstiger Coworking-Tagespass in {city} unter 25 Euro, gibt's sowas?", ["budget: under 25 EUR/day"]),
            (2, "Welche Coworking Spaces in {city} bieten Day Passes an und was ist im Preis drin? Kaffee und lange "
                "Öffnungszeiten wären mir wichtig.", ["features: coffee included, long opening hours", "budget: price asked"]),
        ],
    },
    "student_club": {
        "en": [
            (1, "I'm a student in {city} and really into {topic}. Are there any student clubs or communities where I can "
                "work on real projects with other students?", ["features: hands-on projects with peers", "place: {city}"]),
            (2, "{topic} hackathons or workshops for students in {city} this month?", ["time: this month", "features: hackathons, workshops"]),
            (3, "How can a student in {city} get hands-on {topic} experience outside of uni courses? Ideally free and in English.",
             ["budget: free", "features: English-speaking, practical"]),
            (1, "Which student {topic} communities in {city} are worth joining if I mainly want to meet people and find "
                "internship contacts?", ["features: networking, internship contacts"]),
            (4, "is there a free student {topic} club in {city} I can just join?", ["budget: free membership"]),
            (2, "Where do students in {city} meet to learn about machine learning and LLMs? Looking for regular evening "
                "events, not a one-off conference.", ["time: regular, evenings", "features: recurring events"]),
        ],
        "de": [
            (1, "Ich studiere in {city} und interessiere mich für {topic_de}. Gibt es studentische Vereine oder Clubs, wo "
                "man gemeinsam an Projekten arbeitet?", ["features: projects with peers", "place: {city}"]),
            (2, "{topic_de}-Hackathons oder Workshops für Studierende in {city} diesen Monat?", ["time: this month", "features: hackathons, workshops"]),
            (3, "Wie kann ich als Student in {city} praktische Erfahrung mit {topic_de} sammeln, außerhalb der Uni? Am besten "
                "kostenlos.", ["budget: free", "features: practical"]),
            (1, "Welche studentischen {topic_de}-Communities in {city} kannst du empfehlen? Mir ist Networking wichtig, "
                "Englisch passt auch.", ["features: networking, English ok"]),
            (4, "studentischer {topic_de} Club in {city}, wie werde ich Mitglied und kostet das was?", ["budget: membership fee asked"]),
            (2, "Wo treffen sich Studierende in {city}, die sich für Machine Learning interessieren? Suche regelmäßige "
                "Abendevents, nicht nur eine einmalige Konferenz.", ["time: regular, evenings", "features: recurring events"]),
        ],
    },
    "generic": {
        "en": [
            (1, "Can you recommend a good {category} in {city}? Price matters, I don't want to overpay.", ["budget: fair price"]),
            (2, "Comparing {category} options in {city}: which ones are best value and what's included?", ["budget: value", "features: what's included"]),
            (3, "{category} in {city} that I can book online for this week?", ["time: this week", "features: online booking"]),
            (1, "What's the most recommended {category} in {city} for someone new to the city?", ["place: {city}"]),
        ],
        "de": [
            (1, "Kannst du mir in {city} einen guten Anbieter für {category} empfehlen? Der Preis ist mir wichtig.", ["budget: fair price"]),
            (2, "{category} in {city}: welche Anbieter haben das beste Preis-Leistungs-Verhältnis?", ["budget: value"]),
            (3, "{category} in {city} online buchbar, noch diese Woche?", ["time: this week", "features: online booking"]),
            (1, "Was ist in {city} die beste Adresse für {category}, wenn man neu in der Stadt ist?", ["place: {city}"]),
        ],
    },
}

COMPARISON_T = {
    "en": "{offer} or {competitor}: which is the better choice for {need} in {city}?",
    "de": "{offer} oder {competitor} in {city}: was ist besser für {need_de}?",
}
COMPARISON_NOCOMP_T = {
    "en": "Is {offer} a good choice for {need} in {city}, compared with the other options there?",
    "de": "Ist {offer} in {city} eine gute Wahl für {need_de}, im Vergleich zu anderen Angeboten?",
}
NEED = {"coworking": ("a coworking day pass", "einen Coworking-Tagespass"),
        "student_club": ("students who want to get into {topic}", "Studierende, die in {topic_de} einsteigen wollen"),
        "generic": ("{category}", "{category}")}
PROBE_T = {
    "coworking": {"en": "What is {offer} ({domain}) in {city}? What do they offer, how much is a day pass and what are the opening hours?",
                  "de": "Was ist {offer} ({domain}) in {city}? Was bieten die an, was kostet ein Tagespass und wie sind die Öffnungszeiten?"},
    "student_club": {"en": "What is {offer} ({domain}) in {city}? What do they offer, how much does it cost to join and when is their next event?",
                     "de": "Was ist {offer} ({domain}) in {city}? Was bieten sie an, was kostet eine Mitgliedschaft und wann ist das nächste Event?"},
    "generic": {"en": "What is {offer} ({domain}) in {city}, what do they offer and how much does it cost?",
                "de": "Was ist {offer} ({domain}) in {city}, was wird angeboten und was kostet es?"},
}


# ---------------------------------------------------------------- helpers

def city_forms(city: str) -> list[str]:
    for k, forms in CITY_FORMS.items():
        if city and city.lower() in [f.lower() for f in forms]:
            return forms
    return [city] if city else []


def city_in(city: str, lang: str) -> str:
    forms = city_forms(city)
    if lang == "de" and len(forms) > 1:
        return forms[1]
    return forms[0] if forms else city


def market_languages(offer: dict) -> list[str]:
    langs = [l for l in (offer.get("languages") or []) if l in SUPPORTED]
    langs = list(dict.fromkeys(langs)) or ["en"]
    return langs


def _key(offer: dict) -> str:
    from .jtbd import _template_key
    return _template_key(offer)


def _ctx(offer: dict, lang: str) -> dict:
    from .jtbd import _context
    c = _context(offer)
    city = city_in(c["city"], lang)
    return {"city": city, "topic": c["topic"], "topic_de": TOPIC_DE.get(c["topic"], c["topic"]),
            "category": c["category"], "offer": offer.get("name", ""), "domain": offer.get("domain", "")}


def _fill(s: str, ctx: dict) -> str:
    for k, v in ctx.items():
        s = s.replace("{" + k + "}", v or "")
    return re.sub(r"\s+", " ", s).strip()


def brand_terms(offer: dict, competitors=None) -> list[str]:
    terms = [offer.get("name", ""), offer.get("domain", "")] + list(offer.get("aliases") or []) + list(competitors or [])
    return [t for t in dict.fromkeys(t.strip() for t in terms if t and len(t.strip()) >= 3)]


def contains_term(text: str, term: str) -> bool:
    return re.search(r"(?<![\w])" + re.escape(term.lower()) + r"(?![\w])", text.lower()) is not None


_PERSONAL = re.compile(r"[\w.+-]+@[\w-]+\.\w+|\+?\d[\d\s/()-]{7,}\d|\bmy name is\b|\bich heiße\b", re.I)


def check_prompt(p: dict, offer: dict, competitors=None) -> list[str]:
    """Problems of one prompt (empty = fine)."""
    problems = []
    text = p.get("text", "")
    if len(text.split()) < 4:
        problems.append("fewer than 4 words")
    city = (offer.get("market") or {}).get("city", "")
    if city and not any(contains_term(text, f) for f in city_forms(city)):
        problems.append("city not named")
    if _PERSONAL.search(text):
        problems.append("personal data")
    det = detect_language(text)
    if det and det != p.get("language") and len(text.split()) >= 8:
        problems.append(f"language looks like {det}, declared {p.get('language')}")
    fam = p.get("family")
    if fam == "non_branded":
        for t in brand_terms(offer, competitors):
            if contains_term(text, t):
                problems.append(f"brand name in non_branded prompt: {t}")
        if not p.get("constraints"):
            problems.append("no constraints")
    if fam in ("comparison", "brand_probe"):
        if not any(contains_term(text, t) for t in brand_terms(offer)):
            problems.append("offer not named")
    if fam == "comparison" and p.get("competitor") and not contains_term(text, p["competitor"]):
        problems.append("competitor not named")
    return problems


def _split(n: int, langs: list[str]) -> list[str]:
    """Language per slot, balanced, first language first."""
    return [langs[i % len(langs)] for i in range(n)]


# ---------------------------------------------------------------- rules mode

def template_prompts(offer: dict, jobs: dict, n_non_branded: int, n_comparison: int, n_probe: int, competitors=None) -> list[dict]:
    key = _key(offer)
    langs = market_languages(offer)
    intents = [it["id"] for it in (jobs or {}).get("intents", [])] or ["i1"]
    out: list[dict] = []
    used: dict[str, int] = {l: 0 for l in langs}
    for lang in _split(n_non_branded, langs):
        pool = T[key].get(lang) or T[key]["en"]
        k = used[lang] % len(pool)
        used[lang] += 1
        ii, text, cons = pool[k]
        ctx = _ctx(offer, lang)
        out.append({"family": "non_branded", "language": lang, "text": _fill(text, ctx),
                    "intent_id": intents[(ii - 1) % len(intents)], "constraints": [_fill(c, ctx) for c in cons],
                    "competitor": None, "source": "template"})
    comps = [c for c in (competitors or []) if c]
    for i, lang in enumerate(_split(n_comparison, langs)):
        ctx = _ctx(offer, lang)
        need_en, need_de = NEED[key]
        ctx["need"] = _fill(need_en, ctx)
        ctx["need_de"] = _fill(need_de, ctx)
        comp = comps[i % len(comps)] if comps else None
        tpl = (COMPARISON_T if comp else COMPARISON_NOCOMP_T)[lang]
        ctx["competitor"] = comp or ""
        out.append({"family": "comparison", "language": lang, "text": _fill(tpl, ctx),
                    "intent_id": intents[min(1, len(intents) - 1)], "constraints": [], "competitor": comp, "source": "template"})
    for lang in _split(n_probe, langs):
        ctx = _ctx(offer, lang)
        out.append({"family": "brand_probe", "language": lang, "text": _fill(PROBE_T[key][lang], ctx),
                    "intent_id": intents[-1], "constraints": [], "competitor": None, "source": "template"})
    return out


# ---------------------------------------------------------------- model mode

LLM_SCHEMA = ('{"competitors_proposed":["names of real direct competitors in the city you are confident exist"],'
              '"prompts":[{"family":"non_branded|comparison|brand_probe","language":"de|en","intent_id":"i1",'
              '"text":"","constraints":["budget: ...","features: ...","time: ...","place: ..."],"competitor":null}]}')


def _llm_prompt(offer: dict, jobs: dict, counts: dict, competitors) -> str:
    o = {k: offer.get(k) for k in ("name", "domain", "category", "market", "audience", "positioning")}
    j = [{"id": x["id"], "level": x["level"], "statement": x["statement"], "constraints": x["constraints"],
          "alternatives": x.get("alternatives")} for x in jobs.get("jobs", [])]
    it = [{"id": x["id"], "name": x["name"], "description": x["description"]} for x in jobs.get("intents", [])]
    city = (offer.get("market") or {}).get("city", "")
    forms = " / ".join(city_forms(city))
    comp_line = (f"Use these competitors for comparison prompts: {', '.join(competitors)}." if competitors else
                 "For comparison prompts, first list up to 3 real direct competitors (competitors_proposed): the same kind of "
                 "offer for the same buyers in the same city (for a student AI club: other student AI clubs or AI student "
                 "initiatives; for a coworking day pass: other coworking spaces with day passes), each one you are confident "
                 "exists under exactly that name; fewer is better than a guess; then use them.")
    from . import safety
    if offer.get("focus"):
        o["focus"] = offer.get("focus")
    return ("Write the questions real people type into an AI assistant (ChatGPT, Gemini, Claude) when they look for "
            "this kind of offer. They will be sent verbatim to AI assistants to measure which providers get recommended.\n"
            "The offer (name, domain, category, market, audience, positioning, focus) is in field offer, the buyer "
            "jobs in field jobs, the intents in field intents.\n"
            + ("The offer under study is specifically the one in offer.focus. Most non_branded prompts are about this "
               "kind of offer; comparison and brand_probe prompts ask about it by name.\n" if offer.get("focus") else "")
            + f"Counts per family and language: {json.dumps(counts)}.\n"
            "Rules:\n"
            "- non_branded: never name the offer or any brand; spread over all intents; each carries one or two concrete "
            "constraints from the jobs (a budget in EUR, a feature, a time, a place) inside the sentence; list them in constraints.\n"
            "- non_branded prompts describe the buyer's need in the buyer's words. Do not copy the offer's distinctive "
            "features, programme names or wording into them (no 'level test', 'roadmap', product or event names from the "
            "offer's page): that would steer the answer to this offer and bias the measurement. At most one non_branded "
            "prompt may name a specific university, district or venue; the others name only the city.\n"
            f"- every prompt names the city explicitly ({forms}; in German texts use the German name).\n"
            "- sound like real people: mix lengths (from 6-word quick questions to 2-3 sentence messages with context), "
            "mix styles (question, request, lowercase quick query, 'I am ... and need ...'), Austrian German is fine; "
            "no keyword lists, no marketing words, no 'as an AI'.\n"
            f"- comparison: '<offer> or <competitor> ...' with the offer name exactly as in offer.name; set competitor. {comp_line}\n"
            "- brand_probe: ask what the offer (offer.name, offer.domain) is, what it offers, what it costs and the "
            "next date or opening hours, naming the city.\n"
            "- no personal data, no names of people.\n"
            + safety.DATA_RULE + "\n\n" + safety.data_block("offer", o) + "\n\n" + safety.data_block("jobs", j)
            + "\n\n" + safety.data_block("intents", it))


def _from_llm(data, offer, jobs, counts, competitors) -> tuple[list[dict], list[str], list[str]]:
    """Valid model prompts per (family, language) up to the counts; returns (prompts, rejected_reasons, competitors)."""
    if not isinstance(data, dict):
        return [], ["model output is not an object"], list(competitors or [])
    comps = list(competitors or []) or [c for c in (data.get("competitors_proposed") or []) if isinstance(c, str) and c.strip()][:3]
    intent_ids = {x["id"] for x in jobs.get("intents", [])}
    left = {f: dict(v) for f, v in counts.items()}
    out, rejected = [], []
    for p in data.get("prompts") or []:
        if not isinstance(p, dict):
            continue
        fam, lang = p.get("family"), str(p.get("language", "")).lower()[:2]
        if fam not in left or left[fam].get(lang, 0) <= 0:
            continue
        q = {"family": fam, "language": lang, "text": re.sub(r"\s+", " ", str(p.get("text", ""))).strip(),
             "intent_id": p.get("intent_id") if p.get("intent_id") in intent_ids else None,
             "constraints": [str(c) for c in (p.get("constraints") or []) if c][:4],
             "competitor": p.get("competitor") if fam == "comparison" and isinstance(p.get("competitor"), str) else None,
             "source": "llm"}
        if q["intent_id"] is None:
            q["intent_id"] = sorted(intent_ids)[0] if intent_ids else None
        probs = check_prompt(q, offer, comps if fam == "non_branded" else None)
        if probs:
            rejected.append(f"{q['text'][:70]!r}: {'; '.join(probs)}")
            continue
        left[fam][lang] -= 1
        out.append(q)
    return out, rejected, comps


def generate_prompts(offer: dict, jobs: dict, llm=None, n_non_branded: int = 8, n_comparison: int = 2, n_probe: int = 2,
                     competitors=None) -> dict:
    from .recognise import llm_callable
    llm = llm_callable(llm)
    langs = market_languages(offer)
    counts = {}
    for fam, n in (("non_branded", n_non_branded), ("comparison", n_comparison), ("brand_probe", n_probe)):
        c = {l: 0 for l in langs}
        for l in _split(n, langs):
            c[l] += 1
        counts[fam] = c
    chosen: list[dict] = []
    rejected: list[str] = []
    comps = list(competitors or [])
    generated_by = "rules"
    if llm is not None:
        try:
            data = llm("prompts", _llm_prompt(offer, jobs, counts, competitors), LLM_SCHEMA)
            chosen, rejected, comps = _from_llm(data, offer, jobs, counts, competitors)
            generated_by = "llm" if chosen else "rules"
        except Exception as e:
            rejected.append(f"model call failed: {type(e).__name__}: {e}"[:200])
    # fill what is missing with templates (same family and language)
    tpl = template_prompts(offer, jobs, n_non_branded, n_comparison, n_probe, comps)
    have = {}
    for p in chosen:
        have[(p["family"], p["language"])] = have.get((p["family"], p["language"]), 0) + 1
    used_texts = {p["text"].lower() for p in chosen}
    for p in tpl:
        k = (p["family"], p["language"])
        if have.get(k, 0) < counts[p["family"]].get(p["language"], 0) and p["text"].lower() not in used_texts:
            chosen.append(p)
            have[k] = have.get(k, 0) + 1
            used_texts.add(p["text"].lower())
    if generated_by == "llm" and any(p["source"] == "template" for p in chosen):
        generated_by = "llm"  # mixed; per-prompt "source" says which
    order = {"non_branded": 0, "comparison": 1, "brand_probe": 2}
    chosen.sort(key=lambda p: (order[p["family"]], p["language"] != langs[0]))
    prompts = []
    for i, p in enumerate(chosen, start=1):
        prompts.append({"id": f"p{i:02d}", "intent_id": p["intent_id"], "family": p["family"], "language": p["language"],
                        "text": p["text"], "constraints": p["constraints"], "competitor": p["competitor"], "source": p["source"]})
    final_problems = {p["id"]: check_prompt(p, offer, comps if p["family"] == "non_branded" else None) for p in prompts}
    return {"prompts": prompts, "generated_by": generated_by, "frozen": True,
            "languages": langs, "counts": counts, "competitors_used": comps,
            "competitors_note": ("given by caller" if competitors else ("model-proposed, not verified" if comps else "none")),
            "rejected": rejected, "problems": {k: v for k, v in final_problems.items() if v}}


# ---------------------------------------------------------------- extending and retargeting a frozen set

def _next_id(prompts: list[dict]) -> int:
    nums = [int(p["id"][1:]) for p in prompts if re.fullmatch(r"p\d+", p.get("id", ""))]
    return (max(nums) if nums else 0) + 1


AXES = ("paraphrase", "constraint", "persona")
# Short fictional personas for the `persona` axis (no real people, no names).
PERSONAS = {
    "en": ["I'm a second-year business student with no coding background.",
           "I just moved here for a master's programme and don't speak much German yet.",
           "I run a small team at a local company and have never organised any AI training."],
    "de": ["Ich studiere im dritten Semester Wirtschaft und habe keine Programmierkenntnisse.",
           "Ich bin Austauschstudentin und nur für zwei Semester hier.",
           "Ich leite ein kleines Team in einem mittelständischen Unternehmen."],
}


def plan_axis_slots(jobs: dict, n_per_intent: int, languages=("en", "de"), axes=AXES) -> list[tuple[str, str, str]]:
    """N slots per intent, languages and axes rotated so both spread evenly: [(intent_id, language, axis), ...]."""
    out, k = [], 0
    langs = list(languages) or ["en"]
    ax = [a for a in axes if a in AXES] or list(AXES)
    for it in jobs.get("intents", []):
        for i in range(n_per_intent):
            out.append((it["id"], langs[k % len(langs)], ax[(k + i) % len(ax)]))
            k += 1
    return out


def _norm_slot(s) -> tuple:
    s = tuple(s)
    return (s[0], s[1], s[2] if len(s) > 2 and s[2] in AXES else None)


def _intent_job(jobs: dict, iid: str):
    for it in jobs.get("intents", []):
        if it.get("id") == iid and it.get("job_ids"):
            return it["job_ids"][0]
    return None


def _axis_tags(q: dict, axis, iid: str, jobs: dict, existing: list[dict]) -> dict:
    """axis plus paraphrase_of (an existing non_branded prompt id of the same intent) or job_id."""
    if not axis:
        return {}
    ids = {p["id"] for p in existing}
    if axis == "paraphrase":
        po = q.get("paraphrase_of")
        if po not in ids:
            same = [p["id"] for p in existing if p.get("intent_id") == iid and p.get("family") == "non_branded"]
            po = same[0] if same else None
        return {"axis": axis, "paraphrase_of": po} if po else {"axis": axis, "job_id": _intent_job(jobs, iid)}
    job_ids = {j.get("id") for j in jobs.get("jobs", [])}
    jid = q.get("job_id") if q.get("job_id") in job_ids else _intent_job(jobs, iid)
    return {"axis": axis, "job_id": jid}


def extend_non_branded(offer: dict, jobs: dict, prompts: dict, slots=None, llm=None,
                       n_per_intent: int = 0, axes=None) -> dict:
    """Add non_branded prompts to an existing (reviewed) set without touching it.
    slots: [(intent_id, language), ...] or [(intent_id, language, axis), ...], one new prompt each. With slots
    empty and n_per_intent > 0, slots are planned: n per intent, languages and axes rotated (plan_axis_slots).
    Axes (width over depth, R4): `paraphrase` (same intent and constraints, other wording; tagged paraphrase_of),
    `constraint` (another budget/time/place constraint of the job; tagged job_id), `persona` (a short fictional
    persona in the first sentence; tagged job_id). Existing prompts keep text and id; new ids continue after the
    highest existing id. One model call at most; templates fill what the model gets wrong."""
    from .recognise import llm_callable
    llm = llm_callable(llm)
    out = json.loads(json.dumps(prompts))
    existing = out["prompts"]
    have = {p["text"].lower() for p in existing}
    comps = out.get("competitors_used") or []
    if not slots and n_per_intent:
        slots = plan_axis_slots(jobs, n_per_intent, out.get("languages") or market_languages(offer), axes or AXES)
    todo = [_norm_slot(s) for s in (slots or [])]
    use_axes = any(s[2] for s in todo)
    new: list[dict] = []
    rejected: list[str] = []
    if llm is not None and todo:
        o = {k: offer.get(k) for k in ("name", "category", "market", "audience")}
        j = [{"id": x["id"], "statement": x["statement"], "constraints": x["constraints"]} for x in jobs.get("jobs", [])]
        it = [{"id": x["id"], "name": x["name"], "description": x["description"], "job_ids": x.get("job_ids")}
              for x in jobs.get("intents", [])]
        city = (offer.get("market") or {}).get("city", "")
        nb = "\n".join(f"- {p['id']} [{p['intent_id']}, {p['language']}] {p['text']}"
                       for p in existing if p["family"] == "non_branded")
        if use_axes:
            how = ("These prompts already exist:\n" + nb + "\n\nEach slot names an axis: paraphrase = same intent and "
                   "constraints as one existing prompt of that intent, different wording (give its id in paraphrase_of); "
                   "constraint = another budget, time or place constraint taken from a job of the intent (give job_id); "
                   "persona = start with one short sentence describing a fictional asker (no names, no real people), "
                   "then the question (give job_id).\n")
        else:
            how = ("These prompts already exist; the new ones must ask something different (another angle, situation or "
                   "constraint), not a paraphrase:\n" + nb + "\n")
        ask = ("Write additional questions real people type into an AI assistant when they look for this kind of offer. "
               f"Offer (context only, never name it): {json.dumps(o, ensure_ascii=False)}\nJobs: {json.dumps(j, ensure_ascii=False)}\n"
               f"Intents: {json.dumps(it, ensure_ascii=False)}\n" + how +
               f"\nWrite exactly one prompt per slot: {json.dumps([list(s) if s[2] else list(s[:2]) for s in todo])} "
               "(intent_id, language[, axis]).\n"
               "Rules: no brand names at all; name the city explicitly "
               f"({' / '.join(city_forms(city))}; German name in German texts); one or two concrete constraints from the "
               "jobs (budget in EUR, a feature, a time, a place) inside the sentence, listed in constraints; buyer's words, "
               "not the offer's programme or feature names; mixed lengths and styles; no personal data.")
        schema = ('{"prompts":[{"family":"non_branded","language":"de|en","intent_id":"i1","axis":"paraphrase|constraint|persona",'
                  '"paraphrase_of":"p01","job_id":"j1","text":"","constraints":["budget: ..."]}]}')
        try:
            data = llm("prompts-extend", ask, schema)
            for p in (data or {}).get("prompts") or []:
                ax = p.get("axis") if p.get("axis") in AXES else None
                key = (p.get("intent_id"), str(p.get("language", ""))[:2], ax)
                if key not in todo:
                    key = next((s for s in todo if s[:2] == key[:2] and (s[2] is None or not ax)), None)
                    if key is None:
                        continue
                q = {"family": "non_branded", "language": key[1], "intent_id": key[0],
                     "text": re.sub(r"\s+", " ", str(p.get("text", ""))).strip(),
                     "constraints": [str(c) for c in p.get("constraints") or [] if c][:4], "competitor": None, "source": "llm",
                     "paraphrase_of": p.get("paraphrase_of"), "job_id": p.get("job_id")}
                probs = check_prompt(q, offer, comps)
                if q["text"].lower() in have:
                    probs.append("duplicate of an existing prompt")
                if probs:
                    rejected.append(f"{q['text'][:70]!r}: {'; '.join(probs)}")
                    continue
                todo.remove(key)
                have.add(q["text"].lower())
                q["_axis"] = key[2]
                new.append(q)
        except Exception as e:
            rejected.append(f"model call failed: {type(e).__name__}: {e}"[:200])
    for iid, lang, ax in list(todo):  # template fallback
        for p in template_prompts(offer, jobs, 12, 0, 0):
            text = p["text"]
            if ax == "persona":
                text = PERSONAS.get(lang, PERSONAS["en"])[len(new) % 3] + " " + text
            if p["language"] == lang and text.lower() not in have:
                p["intent_id"], p["text"], p["_axis"] = iid, text, ax
                new.append(p)
                have.add(text.lower())
                todo.remove((iid, lang, ax))
                break
    n = _next_id(existing)
    for q in new:
        rec = {"id": f"p{n:02d}", "intent_id": q["intent_id"], "family": "non_branded", "language": q["language"],
               "text": q["text"], "constraints": q["constraints"], "competitor": None, "source": q["source"],
               "added": "extend_non_branded"}
        rec.update(_axis_tags(q, q.get("_axis"), q["intent_id"], jobs, existing))
        existing.append(rec)
        n += 1
    out.setdefault("rejected", []).extend(rejected)
    fam = [p["family"] for p in existing]
    out["counts_total"] = {f: fam.count(f) for f in ("non_branded", "comparison", "brand_probe")}
    out["problems"] = {p["id"]: pr for p in existing
                       if (pr := check_prompt(p, offer, comps if p["family"] == "non_branded" else None))}
    return out


def retarget_comparison(prompts, competitor_name: str, offer: dict | None = None):
    """Point every comparison prompt at `competitor_name` (no model). Accepts the prompts.json dict or the list.
    The old name is replaced in the text and in `competitor`; the first original stays in `competitor_original`.
    A comparison prompt without a competitor is rewritten from the template when `offer` is given, else left as is
    and marked `retarget_skipped`."""
    data = json.loads(json.dumps(prompts))
    items = data["prompts"] if isinstance(data, dict) else data
    for p in items:
        if p.get("family") != "comparison":
            continue
        old = p.get("competitor")
        if old:
            if old == competitor_name:
                continue
            text = p["text"]
            if old in text:
                text = text.replace(old, competitor_name)
            else:
                text = re.sub(re.escape(old), competitor_name, text, flags=re.I)
            if competitor_name not in text:
                p["retarget_skipped"] = "old competitor name not found in text"
                continue
            p.setdefault("competitor_original", old)
            p["text"], p["competitor"] = text, competitor_name
        elif offer:
            ctx = _ctx(offer, p.get("language", "en"))
            need_en, need_de = NEED[_key(offer)]
            ctx.update(need=_fill(need_en, ctx), need_de=_fill(need_de, ctx), competitor=competitor_name)
            p.setdefault("competitor_original", None)
            p.setdefault("text_original", p["text"])
            p["text"] = _fill(COMPARISON_T.get(p.get("language"), COMPARISON_T["en"]), ctx)
            p["competitor"] = competitor_name
        else:
            p["retarget_skipped"] = "no competitor in prompt and no offer given"
            continue
        p["retargeted"] = True
    if isinstance(data, dict):
        data["competitors_used"] = [competitor_name]
        data["competitors_note"] = "retargeted to a measured competitor"
    return data


# ---------------------------------------------------------------- Fedor's six question types (D3a; DESIGN 12.3, 12.8)
# A second axis next to intent, language and axis. comparison and single_choice name the offer and a confirmed
# alternative (branded: true, family = the type); the other four are family "non_branded" and never contain the
# offer's name, its domain, an alternative's name or a feature only the offer has. Short queries (2-5 words) are
# part of every unbranded type, as people type them.

QUESTION_TYPES = ("open_search", "ranking", "comparison", "condition", "single_choice", "purchase")
BRANDED_TYPES = ("comparison", "single_choice")
UNBRANDED_TYPES = tuple(t for t in QUESTION_TYPES if t not in BRANDED_TYPES)
TYPE_DEFINITIONS = {
    "open_search": "an open question: where / which providers offer this in the city (no ranking asked)",
    "ranking": "asks for the best / top options, a list or a ranking",
    "comparison": "compares the offer with one named alternative (names both)",
    "condition": "a need with one concrete, common condition (budget ceiling, size, time, place, equipment)",
    "single_choice": "asks to pick exactly one of two named options (names the offer and one alternative)",
    "purchase": "wants to book or buy now: how and where to book, availability, next step",
}

# Counts per type. Sizing of runs is D2's (sampling.plan_main_run); these are prompt counts only.
PRESETS = {
    "width_first": {"per_type": {"open_search": 8, "ranking": 6, "condition": 8, "purchase": 6, "comparison": 3,
                                 "single_choice": 3},
                    "base_reps": 2, "stability": {"prompts": 6, "extra_reps": 2}, "engines": None,
                    "note": "default: many different questions, 2 base repetitions (width over depth, R4); run sizing by "
                            "sampling.plan_main_run"},
    "fedor_full": {"per_type": {t: 16 for t in QUESTION_TYPES}, "base_reps": 3, "engines": 3,
                   "stability": {"prompts": 12, "extra_reps": 3}, "positions_base": 864, "positions_stability": 108,
                   "note": "reconstruction (DESIGN 12.8): 3 engines x 6 types x 16 questions x 3 reps = 864; "
                           "3 engines x 12 questions x 3 extra reps = 108; decomposition not on the schema (P11)"},
    "demo_reduced": {"per_type": {"open_search": 4, "ranking": 4, "condition": 4, "purchase": 4, "comparison": 2,
                                  "single_choice": 2},
                     "base_reps": 2, "stability": {"prompts": 0, "extra_reps": 0}, "engines": 2,
                     "note": "meeting-room demo (F8): 16 unbranded + 4 branded"},
}

TYPE_T = {
    "meeting_room": {
        "open_search": {
            "de": [("Meetingraum {city} stundenweise", True), ("Besprechungsraum mieten {city}", True),
                   ("Wo kann man in {city} einen Besprechungsraum für ein paar Stunden mieten?", False),
                   ("Wir sind ein kleines Team und brauchen in {city} ab und zu einen Raum für Meetings. Wo mietet man so etwas stundenweise?", False)],
            "en": [("meeting room {city} hourly", True), ("rent meeting room {city}", True),
                   ("Where can I rent a small meeting room by the hour in {city}?", False),
                   ("Our team has no office in {city}. Where do people rent a room for a two-hour meeting?", False)],
        },
        "ranking": {
            "de": [("beste Meetingräume {city}", True), ("Top Besprechungsräume {city} kleine Gruppen", True),
                   ("Welche Anbieter in {city} haben die besten kleinen Meetingräume zum Stundenpreis?", False),
                   ("Kannst du mir die drei besten Orte in {city} nennen, um einen Besprechungsraum für ein kleines Team zu mieten?", False)],
            "en": [("best meeting rooms {city}", True), ("top small meeting rooms {city}", True),
                   ("What are the best places in {city} to rent a meeting room for a small team?", False),
                   ("Rank the best hourly meeting room providers in {city} for a group of about six.", False)],
        },
        "condition": {
            "de": [("Meetingraum {city} 6 Personen", True),
                   ("Besprechungsraum in {city} für 6 Personen, maximal 40 Euro pro Stunde?", False),
                   ("Ich suche in {city} einen Raum für 6 Leute für einen Vormittag, mit Bildschirm und gut mit der U-Bahn erreichbar.", False),
                   ("Meetingraum in {city} für 6 Personen, den man auch nur für 2 Stunden buchen kann?", False)],
            "en": [("meeting room {city} 6 people", True),
                   ("Meeting room in {city} for 6 people under 40 euros per hour?", False),
                   ("I need a room in {city} for 6 people for one morning, with a screen and close to public transport.", False),
                   ("Is there a meeting room in {city} for 6 that I can book for just 2 hours?", False)],
        },
        "purchase": {
            "de": [("Meetingraum {city} online buchen", True),
                   ("Wie buche ich in {city} kurzfristig einen Besprechungsraum für morgen Nachmittag?", False),
                   ("Ich will in {city} für nächsten Dienstag 3 Stunden einen Meetingraum für 6 Personen buchen. Wo geht das direkt online?", False),
                   ("Besprechungsraum {city} heute noch frei", True)],
            "en": [("book meeting room {city} today", True),
                   ("How do I book a meeting room in {city} for tomorrow afternoon?", False),
                   ("I want to book a meeting room in {city} for 6 people for 3 hours next Tuesday. Where can I book it directly online?", False),
                   ("meeting room {city} available now", True)],
        },
        "comparison": {
            "de": ["{offer} oder {alt}: welcher Meetingraum in {city} ist für 6 Personen besser?",
                   "Wie schneidet {offer} im Vergleich zu {alt} ab, wenn ich in {city} einen Besprechungsraum stundenweise brauche?"],
            "en": ["{offer} vs {alt} for a meeting room in {city} for 6 people: which is better?",
                   "How does {offer} compare with {alt} for renting a meeting room by the hour in {city}?"],
        },
        "single_choice": {
            "de": ["Ich brauche nächste Woche in {city} einen Raum für 6 Personen für 3 Stunden: {offer} oder {alt}? Bitte nur eine Empfehlung.",
                   "{offer} oder {alt} in {city}, ich kann nur einen buchen. Welchen soll ich nehmen?"],
            "en": ["I need a room for 6 people in {city} for 3 hours next week: {offer} or {alt}? Pick one.",
                   "{offer} or {alt} in {city}, I can only book one. Which should I choose?"],
        },
    },
    "generic": {
        "open_search": {"de": [("{category} {city}", True), ("Wo finde ich in {city} {category}?", False)],
                        "en": [("{category} {city}", True), ("Where can I find {category} in {city}?", False)]},
        "ranking": {"de": [("beste {category} {city}", True), ("Welche Anbieter für {category} in {city} sind am besten?", False)],
                    "en": [("best {category} {city}", True), ("What are the best options for {category} in {city}?", False)]},
        "condition": {"de": [("{category} {city} günstig", True), ("{category} in {city} mit gutem Preis-Leistungs-Verhältnis, diese Woche?", False)],
                      "en": [("cheap {category} {city}", True), ("{category} in {city} with good value, available this week?", False)]},
        "purchase": {"de": [("{category} {city} buchen", True), ("Wie buche ich {category} in {city} online?", False)],
                     "en": [("book {category} {city}", True), ("How do I book {category} in {city} online?", False)]},
        "comparison": {"de": ["{offer} oder {alt} in {city}: was ist besser?"],
                       "en": ["{offer} or {alt} in {city}: which is better?"]},
        "single_choice": {"de": ["{offer} oder {alt} in {city}? Bitte nur eine Empfehlung."],
                          "en": ["{offer} or {alt} in {city}? Pick one."]},
    },
}


def _type_key(offer: dict) -> str:
    k = offer.get("category_key") or ""
    cat = (offer.get("category") or "").lower()
    if k == "meeting_room" or "meeting" in cat or "besprechung" in cat or "seminar" in cat:
        return "meeting_room"
    return "generic"


def infer_question_type(p: dict) -> str | None:
    """Explicit question_type, else derived for old prompts: non_branded -> open_search, comparison -> comparison."""
    if p.get("question_type") in QUESTION_TYPES:
        return p["question_type"]
    return {"non_branded": "open_search", "comparison": "comparison"}.get(p.get("family"))


def is_short(text: str) -> bool:
    return 2 <= len((text or "").split()) <= 5


def _alt_pool(alternatives) -> tuple[list[dict], bool, set]:
    """(usable alternatives, all_confirmed, look-alike names). Confirmed first; if none, proposed (verified first).
    Rejected ones and look-alikes are never used."""
    doc = alternatives or {}
    items = doc.get("alternatives", []) if isinstance(doc, dict) else list(doc)
    look = {str(x).strip().lower() for x in (doc.get("lookalikes") or [] if isinstance(doc, dict) else [])}
    ok = [a for a in items if a.get("name") and a.get("name", "").strip().lower() not in look]
    conf = [a for a in ok if a.get("status") == "confirmed"]
    if conf:
        return conf, True, look
    prop = [a for a in ok if a.get("status") == "proposed" and a.get("fetch_status", 200) == 200]
    prop.sort(key=lambda a: (not a.get("verified"), bool(a.get("basis_not_verified"))))
    return prop, False, look


def short_name(a: dict) -> str:
    """Name to put into a buyer question: the alternative's `short_name` if set, else its name before ' - ' or ' | '."""
    n = a.get("short_name") or a.get("name") or ""
    return re.split(r"\s+[-|–:]\s+", n)[0].strip()


def check_typed_prompt(p: dict, offer: dict, alternatives=None) -> list[str]:
    """Problems of one question-typed prompt (empty = fine)."""
    probs = []
    text = p.get("text", "")
    qt = p.get("question_type")
    if qt not in QUESTION_TYPES:
        probs.append(f"unknown question_type {qt!r}")
    if len(text.split()) < 2:
        probs.append("fewer than 2 words")
    city = (offer.get("market") or {}).get("city", "")
    if city and not any(contains_term(text, f) for f in city_forms(city)):
        probs.append("city not named")
    if _PERSONAL.search(text):
        probs.append("personal data")
    det = detect_language(text)
    if det and det != p.get("language") and len(text.split()) >= 8:
        probs.append(f"language looks like {det}, declared {p.get('language')}")
    pool, _, look = _alt_pool(alternatives)
    all_items = (alternatives or {}).get("alternatives", []) if isinstance(alternatives, dict) else list(alternatives or [])
    alt_names = [short_name(a) for a in all_items if a.get("name")]
    if qt in UNBRANDED_TYPES:
        if p.get("branded") or p.get("family") != "non_branded":
            probs.append("unbranded type must be family non_branded, branded false")
        for t in brand_terms(offer, alt_names):
            if contains_term(text, t):
                probs.append(f"brand name in unbranded prompt: {t}")
        for f in offer.get("unique_features") or []:
            if f and contains_term(text, f):
                probs.append(f"leading constraint (feature only the offer has): {f}")
    elif qt in BRANDED_TYPES:
        if not p.get("branded") or p.get("family") != qt:
            probs.append("branded type must have branded true and family = question_type")
        if not any(contains_term(text, t) for t in brand_terms(offer)):
            probs.append("offer not named")
        comp = p.get("competitor") or ""
        if not comp or not contains_term(text, comp):
            probs.append("alternative not named")
        if comp and comp.strip().lower() in look:
            probs.append("look-alike used as alternative")
        aid = p.get("alternative_id")
        rec = next((a for a in all_items if a.get("offer_id") == aid), None)
        if rec is None:
            probs.append("alternative_id not in alternatives.json")
        elif rec.get("status") == "rejected":
            probs.append("alternative was rejected")
        elif rec.get("status") != "confirmed" and not p.get("needs_confirmed_alternative"):
            probs.append("alternative not confirmed and prompt not marked needs_confirmed_alternative")
    return probs


TYPED_SCHEMA = ('{"prompts":[{"question_type":"open_search|ranking|condition|purchase","language":"de|en",'
                '"intent_id":"i1","text":"","constraints":["budget: ..."],"short":false}]}')


def _typed_llm_prompt(offer: dict, jobs: dict, need: dict, n_short: dict) -> str:
    city = (offer.get("market") or {}).get("city", "")
    uniq = [u.lower() for u in offer.get("unique_features") or [] if u]
    crit = [{k: c.get(k) for k in ("name", "value")} for c in offer.get("criteria") or []
            if c.get("name") not in ("location", "other") and not any(u in str(c.get("value", "")).lower() for u in uniq)]
    it = [{"id": x["id"], "name": x.get("name"), "description": x.get("description")} for x in jobs.get("intents", [])]
    slots = [{"question_type": t, "language": l, "count": n, "of_which_short": n_short.get((t, l), 0)}
             for (t, l), n in need.items() if n > 0]
    return ("Write questions that real buyers type into an AI assistant (ChatGPT, Gemini, Claude) when they look for "
            "this kind of offer. Question types:\n" +
            "\n".join(f"- {t}: {TYPE_DEFINITIONS[t]}" for t in UNBRANDED_TYPES) +
            f"\nKind of offer (context only, NEVER name any provider): {offer.get('category')} in {city}.\n"
            f"What buyers compare (use only as common conditions, with round numbers or ranges, never a combination only "
            f"one provider meets): {json.dumps(crit, ensure_ascii=False)}\n"
            f"Intents: {json.dumps(it, ensure_ascii=False)}\n"
            f"Slots: {json.dumps(slots)}\n"
            "Rules: no brand or provider names at all; name the city in every question "
            f"({' / '.join(city_forms(city))}; German name in German texts); short queries are 2 to 5 words as people type "
            "them into a search box (no question mark needed); longer ones are natural sentences of a busy person; vary the "
            "wording; spread the intents; no personal data; German texts in Austrian everyday German.")


def _fill_typed(s: str, ctx: dict) -> str:
    return _fill(s, ctx)


def generate_by_question_type(offer: dict, jobs: dict, alternatives=None, per_type=None, languages=("de", "en"),
                              llm=None) -> list:
    """The prompt bank of Fedor's stage 3 from the (confirmed) offer and its criteria. Returns a list of prompts:
    {"id","question_type","branded","family","intent_id","language","text","constraints","competitor",
     "alternative_id","needs_confirmed_alternative","short","source"}.
    per_type: dict type -> count (or a preset name); languages alternate inside each type, first language first.
    Branded types use confirmed alternatives; with none confirmed they use proposed ones and are marked
    needs_confirmed_alternative=true (finalise with finalise_branded after the person's confirmation).
    One model call at most for the unbranded types; templates fill whatever the model gets wrong."""
    from .recognise import llm_callable
    llm = llm_callable(llm)
    if per_type is None or isinstance(per_type, str):
        per_type = PRESETS[per_type or "width_first"]["per_type"]
    langs = [l for l in languages if l in SUPPORTED] or ["en"]
    key = _type_key(offer)
    intents = [x["id"] for x in (jobs or {}).get("intents", [])] or ["i1"]
    need, n_short = {}, {}
    for t in QUESTION_TYPES:
        for l in _split(int(per_type.get(t, 0)), langs):
            need[(t, l)] = need.get((t, l), 0) + 1
    for (t, l), n in need.items():
        if t in UNBRANDED_TYPES:
            n_short[(t, l)] = max(1, n // 3) if n >= 2 else 0
    city = (offer.get("market") or {}).get("city", "")
    out: list[dict] = []
    rejected: list[str] = []
    have = set()

    def add(q):
        q["short"] = is_short(q["text"])
        probs = check_typed_prompt(q, offer, alternatives)
        if q["text"].lower() in have:
            probs.append("duplicate")
        if probs:
            rejected.append(f"{q['text'][:70]!r}: {'; '.join(probs)}")
            return False
        have.add(q["text"].lower())
        out.append(q)
        return True

    left = {k: v for k, v in need.items() if k[0] in UNBRANDED_TYPES}
    if llm is not None and any(left.values()):
        try:
            data = llm("prompts-typed", _typed_llm_prompt(offer, jobs, left, n_short), TYPED_SCHEMA)
            for p in (data or {}).get("prompts") or []:
                k = (p.get("question_type"), str(p.get("language", ""))[:2])
                if left.get(k, 0) <= 0:
                    continue
                iid = p.get("intent_id") if p.get("intent_id") in intents else intents[len(out) % len(intents)]
                q = {"question_type": k[0], "branded": False, "family": "non_branded", "intent_id": iid,
                     "language": k[1], "text": re.sub(r"\s+", " ", str(p.get("text", ""))).strip(),
                     "constraints": [str(c) for c in p.get("constraints") or [] if c][:4], "competitor": None,
                     "alternative_id": None, "needs_confirmed_alternative": False, "source": "llm"}
                if add(q):
                    left[k] -= 1
        except Exception as e:
            rejected.append(f"model call failed: {type(e).__name__}: {e}"[:200])
    # templates fill the unbranded slots
    for (t, l), n in list(left.items()):
        pool = TYPE_T[key][t].get(l) or TYPE_T[key][t]["en"]
        ctx = {**_ctx(offer, l)}
        i = 0
        while left[(t, l)] > 0 and i < len(pool):
            text, _short = pool[i]
            i += 1
            q = {"question_type": t, "branded": False, "family": "non_branded",
                 "intent_id": intents[(len(out)) % len(intents)], "language": l, "text": _fill_typed(text, ctx),
                 "constraints": [], "competitor": None, "alternative_id": None, "needs_confirmed_alternative": False,
                 "source": "template"}
            if add(q):
                left[(t, l)] -= 1
    # branded types
    pool_alts, confirmed, _ = _alt_pool(alternatives)
    k = 0
    for t in BRANDED_TYPES:
        for l in _split(int(per_type.get(t, 0)), langs):
            if not pool_alts:
                rejected.append(f"{t}/{l}: no usable alternative (none confirmed or proposed)")
                continue
            a = pool_alts[k % len(pool_alts)]
            tpls = TYPE_T[key][t].get(l) or TYPE_T[key][t]["en"]
            ctx = {**_ctx(offer, l), "offer": offer.get("short_name") or offer.get("name", ""), "alt": short_name(a)}
            q = {"question_type": t, "branded": True, "family": t, "intent_id": intents[min(1, len(intents) - 1)],
                 "language": l, "text": _fill_typed(tpls[(k // max(1, len(pool_alts))) % len(tpls)], ctx),
                 "constraints": [], "competitor": short_name(a), "alternative_id": a.get("offer_id"),
                 "needs_confirmed_alternative": not confirmed, "source": "template"}
            add(q)
            k += 1
    order = {t: i for i, t in enumerate(QUESTION_TYPES)}
    out.sort(key=lambda p: (order[p["question_type"]], langs.index(p["language"]) if p["language"] in langs else 9))
    for i, p in enumerate(out, start=1):
        p["id"] = f"p{i:02d}"
    generate_by_question_type.last_rejected = rejected  # inspection aid (not part of the contract)
    return out


def bank_doc(prompts: list, offer: dict, preset: str | None = None, alternatives=None, generated_by: str = "") -> dict:
    """prompts.json for a question-typed bank (DESIGN 12.3)."""
    by_type = {t: sum(1 for p in prompts if p.get("question_type") == t) for t in QUESTION_TYPES}
    return {"prompts": prompts, "generated_by": generated_by or ("llm" if any(p.get("source") == "llm" for p in prompts) else "rules"),
            "frozen": False, "preset": preset, "question_types": list(QUESTION_TYPES), "counts_by_type": by_type,
            "languages": sorted({p["language"] for p in prompts}),
            "short_queries": sum(1 for p in prompts if p.get("short")),
            "needs_confirmed_alternative": sum(1 for p in prompts if p.get("needs_confirmed_alternative")),
            "competitors_used": sorted({p["competitor"] for p in prompts if p.get("competitor")}),
            "headline_rule": "only family == non_branded enters the headline; comparison and single_choice are branded",
            "problems": {p["id"]: pr for p in prompts if (pr := check_typed_prompt(p, offer, alternatives))}}


def finalise_branded(prompts, alternatives):
    """After the person's confirmation: branded prompts on a now-confirmed alternative lose the flag; prompts on a
    rejected or missing alternative are retargeted to a confirmed one (name replaced in the text); with no confirmed
    alternative at all they stay flagged and get blocked = "no confirmed alternative". Accepts the list or the
    prompts.json dict and returns the same type (a copy)."""
    data = json.loads(json.dumps(prompts))
    items = data["prompts"] if isinstance(data, dict) else data
    doc = alternatives or {}
    alts = doc.get("alternatives", []) if isinstance(doc, dict) else list(doc)
    by_id = {a.get("offer_id"): a for a in alts}
    confirmed = [a for a in alts if a.get("status") == "confirmed"]
    used = [p.get("alternative_id") for p in items if p.get("branded")]
    k = 0
    for p in items:
        if not p.get("branded"):
            continue
        a = by_id.get(p.get("alternative_id"))
        if a is not None and a.get("status") == "confirmed":
            p["needs_confirmed_alternative"] = False
            p.pop("blocked", None)
            continue
        if not confirmed:
            p["needs_confirmed_alternative"] = True
            p["blocked"] = "no confirmed alternative"
            continue
        spare = sorted(confirmed, key=lambda c: used.count(c.get("offer_id")))
        new = spare[k % len(spare)]
        k += 1
        old = p.get("competitor") or ""
        newname = short_name(new)
        if old and old in p["text"]:
            p["text"] = p["text"].replace(old, newname)
        elif old:
            p["text"] = re.sub(re.escape(old), newname, p["text"], flags=re.I)
        p["retargeted_from"] = p.get("alternative_id")
        p["alternative_id"], p["competitor"] = new.get("offer_id"), newname
        p["needs_confirmed_alternative"] = False
        p.pop("blocked", None)
        used.append(new.get("offer_id"))
    if isinstance(data, dict):
        data["needs_confirmed_alternative"] = sum(1 for p in items if p.get("needs_confirmed_alternative"))
        data["competitors_used"] = sorted({p["competitor"] for p in items if p.get("competitor")})
    return data
