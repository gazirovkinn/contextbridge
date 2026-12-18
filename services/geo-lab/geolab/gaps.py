"""Gap analysis (owner: B3).

find_gaps(offer, answers, parsed_list, entities, metrics, readiness, llm=None, fetch=None, jobs=None, prompts=None) -> gaps

Kinds:
- visibility: per intent x engine cell (and overall), offer mention rate vs the leading competitors (from metrics);
- positioning: lost direct comparisons (metrics.comparison) and negative sentiment;
- source: domains the engines cite most; at most 5 of the most cited pages are fetched politely and checked
  for whether the offer is named there;
- criterion: which criteria of choice the answers use and what they say about competitors vs the offer
  (one batched model call with answer ids and URLs as evidence; rules over brand snippets with llm=None);
- stale_fact: facts the judge marked contradicts/stale (parsed.offer_facts);
- technical: readiness checks with status fail/warn.
Every gap carries evidence URLs, answer ids and data points ("назван в 3 из 24 ответов"). Texts are Russian.
"""
from __future__ import annotations

import json
import re
import urllib.parse
from collections import Counter, defaultdict

SEV_ORDER = {"high": 0, "medium": 1, "low": 2}
MAX_IDS = 40

CRITERIA = {
    "цена": ["price", "preis", "€", "eur", "euro", "cost", "kost", "cheap", "günstig", "affordable", "free", "kostenlos", "gratis", "fee"],
    "расположение": ["location", "lage", "central", "zentral", "u-bahn", "district", "bezirk", "near", "nähe", "located"],
    "оснащение": ["wifi", "wi-fi", "wlan", "desk", "monitor", "meeting room", "besprechungsraum", "phone booth", "kitchen", "coffee", "kaffee"],
    "сообщество и нетворкинг": ["community", "network", "networking", "netzwerk", "peers", "members", "mitglieder"],
    "мероприятия": ["event", "workshop", "hackathon", "meetup", "talk", "veranstaltung", "speaker", "lecture"],
    "часы работы": ["opening hours", "öffnungszeiten", "24/7", "open until", "geöffnet", "hours"],
    "язык": ["english", "englisch", "international", "german-speaking", "deutschsprachig"],
    "как присоединиться": ["join", "membership", "mitglied", "sign up", "anmelden", "apply", "register", "day pass", "tagespass"],
    "отзывы и репутация": ["rating", "review", "bewertung", "reputation", "well-known", "popular", "beliebt", "renowned"],
    "практические проекты": ["project", "hands-on", "practical", "praktisch", "build", "projekt"],
}
CLAIM_KIND_FOR = {"цена": "price", "мероприятия": "event", "расположение": "location", "часы работы": "other"}


def _ids(xs, limit=MAX_IDS):
    return sorted(dict.fromkeys(xs))[:limit]


def _metric(m):
    return m if isinstance(m, dict) else {}


def _rate_text(k, n):
    return f"{k} из {n}"


def names(offer) -> dict:
    """Name forms that read as correct Russian with and without a name: a quoted brand («SAII») does not decline;
    without a name 'ваш бренд' is declined ('предложение' would read as 'sentence' or 'proposal')."""
    n = ((offer or {}).get("name") or "").strip()
    if n:
        q = f"«{n}»"
        return {"nom": q, "gen": q, "acc": q, "prep": q, "Nom": q, "named": "назван", "wins": "выигрывает"}
    return {"nom": "ваш бренд", "gen": "вашего бренда", "acc": "ваш бренд", "prep": "вашем бренде",
            "Nom": "ваш бренд", "named": "назван", "wins": "выигрывает"}


def in_answers(n: int) -> str:
    """'в 1 ответе', 'в 4 ответах' (prepositional)."""
    return f"в {n} ответе" if (n % 10 == 1 and n % 100 != 11) else f"в {n} ответах"


def _plural_answers(n):
    n10, n100 = n % 10, n % 100
    if n10 == 1 and n100 != 11:
        return "ответа"
    return "ответов"


def _alias_terms(offer):
    terms = [offer.get("name", ""), offer.get("domain", "")] + list(offer.get("aliases") or [])
    return [t for t in dict.fromkeys(x.strip() for x in terms if x and len(x.strip()) >= 3)]


def offer_named(text: str, offer: dict) -> bool:
    try:  # B2's parser is the reference implementation when present
        from .parser import offer_mentioned
        return bool(offer_mentioned(text, offer))
    except Exception:
        tl = (text or "").lower()
        return any(re.search(r"(?<![\w])" + re.escape(t.lower()) + r"(?![\w])", tl) for t in _alias_terms(offer))


def _citations_of(answer):
    return [c.get("url") for c in (answer or {}).get("citations") or [] if isinstance(c, dict) and c.get("url")]


def _top_urls(answer_ids, answers_by_id, parsed_by_id, k=5):
    cnt = Counter()
    for a in answer_ids:
        urls = (parsed_by_id.get(a) or {}).get("cited_urls") or _citations_of(answers_by_id.get(a))
        cnt.update(dict.fromkeys(urls, 1))
    return [u for u, _ in cnt.most_common(k)]


def _brand_hits(parsed, entity_id=None, name=None):
    for b in (parsed or {}).get("brands") or []:
        if entity_id and b.get("entity_id") == entity_id:
            return True
        if name and (b.get("name_raw") or "").strip().lower() == name.strip().lower():
            return True
    return False


# ---------------------------------------------------------------- visibility

def club_competitors(metrics) -> list:
    """metrics.competitors without institutions (universities, schools, public bodies: kind "institution" from
    D2, else a name rule) and without look-alikes: a club is compared with clubs, not with its university."""
    return [c for c in (metrics or {}).get("competitors") or [] if isinstance(c, dict)
            and c.get("type") != "lookalike" and not is_institution(c) and plausible_brand(_with_url(c, metrics))]


def _with_url(c, metrics):
    urls = (metrics or {}).get("_entity_urls") or {}
    return dict(c, url=c.get("url") or urls.get(c.get("entity_id")) or urls.get((c.get("name") or "").lower()))


def visibility_gaps(offer, metrics, answers_by_id, parsed_by_id, intent_names):
    gaps = []
    N = names(offer)
    comps = sorted([c for c in club_competitors(metrics) if c.get("type") in ("direct", "indirect", None)],
                   key=lambda c: -(_metric(c.get("mention_rate")).get("value") or 0))[:3]
    overall = _metric((metrics.get("overall") or {}).get("mention_rate"))

    def comp_counts(den):
        out = []
        for c in comps:
            k = sum(1 for a in den if _brand_hits(parsed_by_id.get(a), c.get("entity_id"), c.get("name")))
            out.append({"name": c.get("name", ""), "value": _rate_text(k, len(den)), "k": k})
        return sorted(out, key=lambda x: -x["k"])

    def make(scope_label, den, num, criterion, extra_dp=None):
        n, k = len(den), len(num)
        if n == 0:
            return None
        rate = k / n
        cv = comp_counts(den)
        lead = cv[0] if cv else None
        if rate >= 0.5 and not (lead and lead["k"] > k):
            return None
        sev = "high" if rate < 0.2 else ("medium" if rate < 0.5 else "low")
        dps = [f"{N['Nom']} {N['named']} в {k} из {n} {_plural_answers(n)} ({scope_label})"]
        if lead and lead["k"] > 0:
            dps.append(f"лидер {lead['name']}: назван в {lead['k']} из {n}")
        dps += extra_dp or []
        comp_ans = [a for a in den if any(_brand_hits(parsed_by_id.get(a), c.get("entity_id"), c.get("name")) for c in comps)]
        return {"kind": "visibility", "criterion": criterion,
                "what_compared": f"доля ответов без бренда, где {N['named']} {N['nom']}, против конкурентов ({scope_label})",
                "finding": "; ".join(dps), "offer_value": _rate_text(k, n),
                "competitor_values": [{"name": c["name"], "value": c["value"]} for c in cv],
                "evidence_urls": _top_urls(comp_ans or den, answers_by_id, parsed_by_id),
                # numbers and ids come from the same Metric (num_ids/den_ids), never from a second count
                "answer_ids": sorted(den), "num_ids": sorted(num), "den_ids": sorted(den),
                "severity": sev, "data_points": dps, "scope": {"label": scope_label}}

    if overall.get("den_ids"):
        extra = []
        if overall.get("value") is not None and overall.get("ci95"):
            lo, hi = overall["ci95"]
            extra.append(f"оценка доли {overall['value']:.2f}, 95% интервал [{lo:.2f}; {hi:.2f}] ({overall.get('ci_method', '')})")
        g = make("все движки и интенты", list(overall["den_ids"]), set(overall.get("num_ids") or []), "видимость в целом", extra)
        if g:
            g["scope"] = {"intent_id": None, "engine": None, "label": "все движки и интенты"}
            gaps.append(g)
    by_i, by_e = metrics.get("by_intent") or {}, metrics.get("by_engine") or {}
    for iid, im in sorted(by_i.items()):
        im = _metric(im.get("mention_rate") if "mention_rate" in im else im)
        for eng, em in sorted(by_e.items()):
            em = _metric(em.get("mention_rate") if "mention_rate" in em else em)
            den = sorted(set(im.get("den_ids") or []) & set(em.get("den_ids") or []))
            num = set(im.get("num_ids") or []) & set(den)
            iname = intent_names.get(iid)
            ilabel = f"интент «{iname}»" if iname else f"интент {iid}"
            label = f"{eng}, {ilabel}"
            g = make(label, den, num, f"видимость: {iname or iid} / {eng}")
            if g:
                g["scope"] = {"intent_id": iid, "intent_name": iname, "engine": eng, "label": label}
                gaps.append(g)
    return gaps


# ---------------------------------------------------------------- positioning

def positioning_gaps(offer, metrics, answers_by_id, parsed_by_id):
    gaps = []
    N = names(offer)
    comp = metrics.get("comparison") or {}
    wr = _metric(comp.get("win_rate"))
    rows = comp.get("rows") or []
    if wr.get("value") is not None and wr["value"] < 0.5 and (wr.get("n") or rows):
        losses = [r for r in rows if r.get("losses", 0) > r.get("wins", 0)]
        dps = [f"{N['Nom']} выигрывает прямое сравнение в доле {wr['value']:.2f} (ничья = 0.5, n = {wr.get('n')})"]
        for r in losses[:3]:
            dps.append(f"против {r.get('competitor')}: побед {r.get('wins', 0)}, ничьих {r.get('ties', 0)}, поражений {r.get('losses', 0)}")
        ids = [a for r in losses for a in r.get("answer_ids") or []] or list(wr.get("den_ids") or [])
        gaps.append({"kind": "positioning", "criterion": "прямое сравнение",
                     "what_compared": "кого движок советует в вопросе «A или B»", "finding": "; ".join(dps),
                     "offer_value": f"{wr['value']:.2f}",
                     "competitor_values": [{"name": r.get("competitor", ""), "value": f"{r.get('losses', 0)} побед конкурента"} for r in losses[:3]],
                     "evidence_urls": _top_urls(ids, answers_by_id, parsed_by_id), "answer_ids": _ids(ids),
                     "severity": "high" if wr["value"] < 0.25 else "medium", "data_points": dps})
    s = _metric((metrics.get("overall") or {}).get("sentiment"))
    if s.get("value") is not None and s["value"] < 0:
        ids = list(s.get("den_ids") or [])
        dps = [f"средняя тональность упоминаний {N['gen']}: {s['value']:.2f} (шкала от -1 до 1, n = {s.get('n')})"]
        gaps.append({"kind": "positioning", "criterion": "тональность", "what_compared": "тон ответов, где назван бренд",
                     "finding": dps[0], "offer_value": f"{s['value']:.2f}", "competitor_values": [],
                     "evidence_urls": _top_urls(ids, answers_by_id, parsed_by_id), "answer_ids": _ids(ids),
                     "severity": "medium", "data_points": dps})
    return gaps


# ---------------------------------------------------------------- sources

def _domain(u):
    h = urllib.parse.urlsplit(u).netloc.lower()
    return h[4:] if h.startswith("www.") else h


def _nb_denominator(metrics, sources, answers_by_id, prompts):
    """(n, label) of the answers the source counts refer to: the metrics' scope (non_branded) when known."""
    den = _metric((metrics.get("overall") or {}).get("mention_rate")).get("den_ids")
    if den:
        return len(den), "ответов на вопросы без бренда"
    for s in sources or []:
        if s.get("share") and s.get("count"):
            return int(round(s["count"] / s["share"])), "ответов на вопросы без бренда"
    if prompts:
        fam = {p["id"]: p.get("family") for p in prompts}
        nb = [a for a in answers_by_id.values() if fam.get(a.get("prompt_id")) == "non_branded"]
        if nb:
            return len(nb), "ответов на вопросы без бренда"
    return len(answers_by_id), "ответов (все семейства вопросов)"


def source_gaps(offer, answers_by_id, parsed_by_id, metrics, fetch, max_pages=5, prompts=None):
    own = (offer.get("domain") or "").lower()
    fam = {p["id"]: p.get("family") for p in prompts or []}
    in_scope = {aid for aid, a in answers_by_id.items() if not fam or fam.get(a.get("prompt_id")) == "non_branded"}
    url_ans = defaultdict(set)
    for aid, p in parsed_by_id.items():
        if aid not in in_scope and in_scope:
            continue
        for u in (p.get("cited_urls") or _citations_of(answers_by_id.get(aid))):
            url_ans[u].add(aid)
    dom_ans = defaultdict(set)
    for u, ids in url_ans.items():
        dom_ans[_domain(u)] |= ids
    sources = metrics.get("sources") or [{"domain": d, "count": len(ids), "answer_ids": sorted(ids)} for d, ids in dom_ans.items()]
    n_den, den_label = _nb_denominator(metrics, metrics.get("sources"), answers_by_id, prompts)
    ranked = [s for s in sorted(sources, key=lambda s: -(s.get("count") or 0)) if s.get("domain") and own not in s["domain"]]
    picked = []
    for s in ranked:
        urls = sorted([u for u in url_ans if _domain(u) == s["domain"]], key=lambda u: -len(url_ans[u])) or list(s.get("urls") or [])
        if urls:
            picked.append((s, urls[0]))
        if len(picked) >= max_pages:
            break
    gaps = []
    N = names(offer)
    for s, url in picked:
        ids = sorted(s.get("answer_ids") or dom_ans.get(s["domain"]) or url_ans[url])
        count = s.get("count") if s.get("count") is not None else len(ids)
        named = None
        note = ""
        if fetch:
            r = fetch(url)
            if r.get("status") == 200 and r.get("text"):
                from .recognise import parse_html
                named = offer_named(parse_html(r["text"], url)["text"], offer)
            else:
                note = "страница не проверена: " + why_not_checked(r)
        elif s.get("mentions_offer") is not None:
            named = bool(s["mentions_offer"])
        if named is True:
            continue
        dps = [f"домен {s['domain']} процитирован в {count} из {n_den} {den_label}"]
        dps.append(f"самая цитируемая страница домена не называет {N['acc']}" if named is False else (note or "упоминание не проверено"))
        gaps.append({"kind": "source", "criterion": f"источник {s['domain']}",
                     "what_compared": "упоминается ли предложение на страницах, которые движки цитируют чаще всего",
                     "finding": "; ".join(dps), "offer_value": "не упомянут" if named is False else "не проверено",
                     "competitor_values": [], "evidence_urls": [url], "answer_ids": ids,
                     "severity": "medium" if count >= max(2, n_den // 5) else "low", "data_points": dps,
                     "source": {"domain": s["domain"], "url": url, "checked": named is not None, "count": count,
                                "denominator": n_den, "denominator_label": den_label}})
    return gaps


# ---------------------------------------------------------------- shared data helpers (D3b, 13.12)

INSTITUTION_RE = re.compile(
    r"(^|\b)(wu|wu wien|wu vienna|tu wien|tu graz|boku|öh|oeh|uni wien|universität|universitaet|university|"
    r"fh\b|fachhochschule|hochschule|technikum|vhs|volkshochschule|wko|ams\b|executive academy|akademie|academy|"
    r"institut|institute|meduni|medizinische|ministerium|stadt wien|caiml)(\b|$)", re.I)
PLATFORM_HOSTS = {"luma.com", "lu.ma", "meetup.com", "eventbrite.com", "eventbrite.at", "linkedin.com", "instagram.com",
                  "facebook.com", "x.com", "twitter.com", "youtube.com", "reddit.com", "github.com", "medium.com",
                  "google.com", "notion.site", "linktr.ee", "allevents.in", "allai.events", "hackevents.net",
                  "netlify.app", "vercel.app", "wikipedia.org", "eventbrite.de", "xing.com", "tiktok.com"}


def is_institution(c: dict | None, name: str | None = None) -> bool:
    """A university, school or public body: never presented as a club's competitor. Uses the entity `kind`
    from D2 when present ("institution"), else a name rule."""
    c = c or {}
    k = c.get("kind") or (c.get("entity") or {}).get("kind")
    if isinstance(k, str) and k:
        return k == "institution"
    n = (name or c.get("name") or "").strip()
    if CLUB_RE.search(n):
        return False  # "TU Wien Robotics Club" is a club at an institution, not the institution
    return bool(n and INSTITUTION_RE.search(n))


CLUB_RE = re.compile(r"\b(club|society|verein|initiative|community|meetup|group|network|hackathon|student[s]? ?(ai)?|"
                     r"association|chapter|lab|labs)\b", re.I)


def plausible_brand(c: dict) -> bool:
    """Drop parser noise among competitors: a single common word without a URL ("Format", "Zeit", "Einstieg",
    "Welthandelsplatz", "Level 1") is not a confirmed competitor; acronyms (SAII, ÖH) and names with a URL stay."""
    n = (c.get("name") or "").strip()
    if not n:
        return False
    if c.get("url") or c.get("domain") or c.get("confirmed"):
        return True
    toks = n.split()
    if len(toks) == 1:
        return n.isupper() and len(n) >= 2
    if re.fullmatch(r"(level|stufe|l)\s*\d+", n, re.I):
        return False
    return not all(t[:1].islower() for t in toks)


def host(u: str) -> str:
    u = (u or "").strip()
    if "://" not in u:
        u = "https://" + u
    h = urllib.parse.urlsplit(u).netloc.lower().split(":")[0]
    return h[4:] if h.startswith("www.") else h


def _reg_domain(h: str) -> str:
    parts = (h or "").split(".")
    return ".".join(parts[-2:]) if len(parts) >= 2 else h


def competitor_domains(offer=None, entities=None, metrics=None, alternatives=None) -> dict:
    """{domain: reason} of the competitors' and look-alikes' own sites, never outreach targets: entity urls
    of direct/indirect/lookalike entities (site roots, not pages on platforms such as meetup or luma), the
    declared look-alikes (`offer.lookalikes`, names that are domains and `lookalike_sources`), confirmed
    alternatives (alternatives.json). Institutions are left out (their pages can list the offer)."""
    out = {}
    offer = offer or {}
    for x in list(offer.get("lookalikes") or []) + [s.get("url", "") for s in offer.get("lookalike_sources") or []
                                                     if isinstance(s, dict)]:
        if isinstance(x, str) and re.search(r"\.[a-z]{2,}(/|$)", x.strip().lower()) and " " not in x.strip():
            out[host(x)] = "двойник (offer.lookalikes)"
    ents = (entities or {}).get("entities") if isinstance(entities, dict) else entities
    for e in ents or []:
        if not isinstance(e, dict) or e.get("type") not in ("direct", "indirect", "lookalike"):
            continue
        if e.get("type") != "lookalike" and is_institution(e):
            continue
        for u in [e.get("url")] + list(e.get("domains") or []) + ([e.get("domain")] if e.get("domain") else []):
            if not isinstance(u, str) or not u.strip():
                continue
            h = host(u)
            path = urllib.parse.urlsplit(u if "://" in u else "https://" + u).path.strip("/")
            if not h or h in PLATFORM_HOSTS or _reg_domain(h) in PLATFORM_HOSTS or path:
                continue
            out[h] = ("двойник" if e.get("type") == "lookalike" else "конкурент") + f" «{e.get('name')}»"
    for c in (metrics or {}).get("competitors") or []:
        if c.get("type") == "lookalike" and isinstance(c.get("url"), str):
            out.setdefault(host(c["url"]), f"двойник «{c.get('name')}»")
    alts = (alternatives or {}).get("alternatives") if isinstance(alternatives, dict) else alternatives
    for a in alts or []:  # FIX1: a rejected alternative is still a rival's own site (Regus, Spaces), never a target
        if isinstance(a, dict) and a.get("status") in ("confirmed", "rejected"):
            for u in (a.get("domain"), a.get("final_url"), a.get("url")):
                if isinstance(u, str) and u.strip():
                    out[host(u)] = (("подтверждённая альтернатива" if a.get("status") == "confirmed"
                                     else "альтернатива, отклонённая на шаге 1") + f" «{a.get('name')}»")
                    break
    own = host(offer.get("final_url") or offer.get("url") or offer.get("domain") or "")
    out.pop(own, None)
    return out


def is_competitor_domain(d: str, blocked: dict) -> str | None:
    d = host(d)
    for b, why in (blocked or {}).items():
        if d == b or d.endswith("." + b):
            return why
    return None


def measurement_dir(answers=None, offer=None, mdir=None):
    """The measurement folder (for pages/, facts.json, alternatives.json): explicit, else from the answers'
    measurement_id under data_root()/measurements. None if not found."""
    from pathlib import Path
    if mdir:
        return Path(mdir)
    mids = {a.get("measurement_id") for a in answers or [] if isinstance(a, dict) and a.get("measurement_id")}
    try:
        from . import data_root
        for mid in sorted(mids):
            p = data_root() / "measurements" / mid
            if p.is_dir():
                return p
    except Exception:
        return None
    return None


def read_json_safe(path, default=None):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return default


def own_page_texts(offer, answers=None, mdir=None) -> list[dict]:
    """[{"url", "text", "source"}] of the offer's own fetched pages: offer.pages[i].text if inline, else
    text_path in the measurement folder; fallback: the page claims joined (source "claims")."""
    out = []
    d = measurement_dir(answers, offer, mdir)
    for pg in (offer or {}).get("pages") or []:
        if not isinstance(pg, dict):
            continue
        txt = pg.get("text")
        if not txt and pg.get("text_path") and d is not None:
            try:
                txt = (d / pg["text_path"]).read_text(encoding="utf-8")
            except OSError:
                txt = None
        if txt:
            out.append({"url": pg.get("url") or (offer or {}).get("url", ""), "text": txt, "source": "page"})
    if not out:
        cl = [c for c in (offer or {}).get("claims") or [] if isinstance(c, dict)]
        if cl:
            out.append({"url": (offer or {}).get("final_url") or (offer or {}).get("url", ""),
                        "text": "\n".join(f"{c.get('value', '')}\n{c.get('text', '')}" for c in cl), "source": "claims"})
    return out


MONTHS = {"jan": 1, "feb": 2, "mar": 3, "mär": 3, "maer": 3, "apr": 4, "may": 5, "mai": 5, "jun": 6, "jul": 7,
          "aug": 8, "sep": 9, "oct": 10, "okt": 10, "nov": 11, "dec": 12, "dez": 12}
WEEKDAYS = {"mon": 0, "mo": 0, "tue": 1, "di": 1, "wed": 2, "mi": 2, "thu": 3, "do": 3, "fri": 4, "fr": 4,
            "sat": 5, "sa": 5, "sun": 6, "so": 6}
_MON = r"(jan|feb|mär|maer|mar|apr|may|mai|jun|jul|aug|sept|sep|oct|okt|nov|dec|dez)[a-zä]*\.?"
DATE_RES = [
    ("dm", re.compile(r"(?<!\d)(\d{1,2})\.?\s+" + _MON + r"(?:\s*,?\s*(20\d\d))?", re.I)),
    ("md", re.compile(r"\b" + _MON + r"\s+(\d{1,2})(?:st|nd|rd|th)?\b(?:,?\s*(20\d\d))?", re.I)),
    ("num", re.compile(r"(?<!\d)(\d{1,2})\.(\d{1,2})\.(20\d\d)(?!\d)")),
    ("iso", re.compile(r"(?<!\d)(20\d\d)-(\d{2})-(\d{2})(?!\d)")),
]
CTA_RE = re.compile(r"save my seat|register|anmelden|sign up|rsvp|book (a|your)|tickets?|jetzt|reserve|join now|platz sichern", re.I)


def _parse_fetch_date(offer):
    import datetime as _dt
    for k in ("fetched_at", "checked_at", "measured_at"):
        v = (offer or {}).get(k)
        if isinstance(v, str) and len(v) >= 10:
            try:
                return _dt.date.fromisoformat(v[:10])
            except ValueError:
                continue
    return None


def dated_items(text: str, fetch_date) -> list[dict]:
    """Dated items on a page: {"phrase", "date" (ISO), "line", "title", "cta", "weekday_matches", "year_inferred"}.
    A date without a year takes the year that matches its weekday (THU, Do) if the line has one, else the year
    closest to the fetch date."""
    import datetime as _dt
    if not text or fetch_date is None:
        return []
    lines = [ln.strip() for ln in text.splitlines()]
    out, seen = [], set()
    for i, ln in enumerate(lines):
        for kind, rx in DATE_RES:
            for m in rx.finditer(ln):
                g = m.groups()
                try:
                    if kind == "dm":
                        day, mon, yr = int(g[0]), MONTHS[g[1].lower()[:3] if g[1].lower()[:3] in MONTHS else g[1].lower()], g[2]
                    elif kind == "md":
                        mon, day, yr = MONTHS[g[0].lower()[:3] if g[0].lower()[:3] in MONTHS else g[0].lower()], int(g[1]), g[2]
                    elif kind == "num":
                        day, mon, yr = int(g[0]), int(g[1]), g[2]
                    else:
                        yr, mon, day = g[0], int(g[1]), int(g[2])
                except (KeyError, ValueError):
                    continue
                wd = next((WEEKDAYS[w.lower()] for w in re.findall(r"\b([A-Za-z]{2,3})\b", ln)
                           if w.lower() in WEEKDAYS and w.upper() == w), None)
                cands = [int(yr)] if yr else [fetch_date.year - 1, fetch_date.year, fetch_date.year + 1]
                dates = []
                for y in cands:
                    try:
                        dates.append(_dt.date(y, mon, day))
                    except ValueError:
                        pass
                if not dates:
                    continue
                if not yr and wd is not None and any(d.weekday() == wd for d in dates):
                    dates = [d for d in dates if d.weekday() == wd]
                d = min(dates, key=lambda d: abs((d - fetch_date).days))
                if d in seen:
                    continue
                seen.add(d)
                ctx = lines[i:i + 4]
                title = next((x for x in lines[i + 1:i + 3] if x and not any(r.search(x) for _, r in DATE_RES)), "")
                out.append({"phrase": ln[:160], "date": d.isoformat(), "line": i + 1, "title": title[:120],
                            "cta": next((c.group(0) for x in ctx for c in [CTA_RE.search(x)] if c), None),
                            "weekday_matches": (wd is None) or d.weekday() == wd, "year_inferred": not yr})
    return out


PAST_RE = re.compile(r"already (past|passed|happened|over|took place)|has (already )?(passed|happened|taken place)|"
                     r"\bis past\b|\bwas held\b|presented as past|presented as passed|took place|\bbereits\b|\bvorbei\b|"
                     r"stattgefunden|already been|last held|прошл|уже прош", re.I)


def load_facts(answers=None, offer=None, mdir=None, facts=None):
    """facts.json of the measurement (D1, DESIGN 12.5) or None."""
    if isinstance(facts, dict):
        return facts
    d = measurement_dir(answers, offer, mdir)
    if d is None:
        return None
    f = read_json_safe(d / "facts.json")
    return f if isinstance(f, dict) and isinstance(f.get("per_answer"), dict) else None


def past_role_answers(answers_by_id, parsed_by_id, facts=None, offer_id="offer", families=None, fam_of=None):
    """{answer_id: {"engine", "statement", "source"}} of answers that call the offer past or not applicable:
    role past_or_not_applicable in facts.json (per_answer[a][offer]); fallback the judge's stored statements
    (parsed.offer_facts text that says the event is over)."""
    out = {}
    fam_of = fam_of or {}
    ok_fam = lambda a: families is None or fam_of.get((answers_by_id.get(a) or {}).get("prompt_id"),
                                                      (answers_by_id.get(a) or {}).get("family")) in families
    per = (facts or {}).get("per_answer") if isinstance(facts, dict) else None
    if isinstance(per, dict) and per:
        by_fact = {f.get("fact_id"): f for f in (facts.get("facts") or []) if isinstance(f, dict)}
        for aid, offers in per.items():
            rec = (offers or {}).get(offer_id) if isinstance(offers, dict) else None
            if not isinstance(rec, dict) or rec.get("role") != "past_or_not_applicable" or not ok_fam(aid):
                continue
            phr = next((by_fact[i].get("phrase") for i in rec.get("fact_ids") or [] if i in by_fact
                        and by_fact[i].get("kind") == "mention"), "") or ""
            out[aid] = {"engine": (answers_by_id.get(aid) or {}).get("engine") or aid.split("-")[1],
                        "statement": clean_md(phr)[:200], "source": "facts.json"}
        return out
    for aid, p in parsed_by_id.items():
        if not p.get("offer_mentioned") or not ok_fam(aid):
            continue
        st = next((f.get("text") for f in p.get("offer_facts") or [] if isinstance(f, dict)
                   and PAST_RE.search(f.get("text") or "")), None)
        if st:
            out[aid] = {"engine": p.get("engine") or (answers_by_id.get(aid) or {}).get("engine", ""),
                        "statement": st[:200], "source": "judge_statements"}
    return out


def stale_own_page_gaps(offer, answers_by_id, parsed_by_id, prompts=None, facts=None, mdir=None):
    """"Your site lies too": a dated item on the offer's own fetched page that lies before the fetch date (an
    event still announced as next), joined with the answers that call the offer past or not applicable. The
    gap names the page as the source of the error (`source_of_error: "own_page"`)."""
    fdate = _parse_fetch_date(offer)
    pages = own_page_texts(offer, list(answers_by_id.values()), mdir)
    if fdate is None or not pages:
        return []
    items = []
    for pg in pages:
        for it in dated_items(pg["text"], fdate):
            if it["date"] < fdate.isoformat():
                items.append(dict(it, url=pg["url"], page_source=pg["source"]))
    if not items:
        return []
    fam = {p["id"]: p.get("family") for p in prompts or []}
    past = past_role_answers(answers_by_id, parsed_by_id, facts=facts, fam_of=fam,
                             families={"non_branded"} if fam else None)
    named = defaultdict(set)
    for aid, p in parsed_by_id.items():
        if p.get("offer_mentioned") and (not fam or fam.get((answers_by_id.get(aid) or {}).get("prompt_id")) == "non_branded"):
            named[p.get("engine") or (answers_by_id.get(aid) or {}).get("engine", "")].add(aid)
    N = names(offer)
    it = sorted(items, key=lambda x: (x["cta"] is None, x["line"]))[0]
    dps = [f"на странице {_short_u(it['url'])}, загруженной {fdate.strftime('%d.%m.%Y')}, ближайшим событием стоит "
           f"«{it['phrase']}»" + (f" ({it['title']})" if it["title"] else "") + (f" с кнопкой «{it['cta']}»" if it["cta"] else "")
           + f": дата {it['date'][8:10]}.{it['date'][5:7]}.{it['date'][:4]} уже прошла"]
    by_e = Counter(v["engine"] for v in past.values())
    for e, k in sorted(by_e.items()):
        dps.append(f"{_engine_label(e)}: в {k} из {len(named.get(e) or ()) or k} ответов, где {N['nom']} {N['named']}, "
                   "событие названо прошедшим или неподходящим")
    if past:
        ex = sorted(past.items())[:2]
        dps.append("примеры: " + "; ".join(f"«{v['statement'][:90]}» ({a})" for a, v in ex))
    if not past:
        dps.append("в ответах прошедшее событие не найдено: ошибка на странице, но движки её пока не повторяют")
    src = next(iter(past.values()))["source"] if past else ("facts.json" if facts else "judge_statements")
    return [{"kind": "stale_fact", "criterion": "устаревшее событие на своей странице",
             "what_compared": "даты на странице предложения против даты загрузки и того, что говорят ответы",
             "finding": "; ".join(dps), "offer_value": it["phrase"], "competitor_values": [],
             "evidence_urls": [it["url"]], "answer_ids": _ids(past.keys()), "severity": "high" if past else "medium",
             "data_points": dps, "source_of_error": "own_page",
             "scope": {"engines": sorted(by_e)} if by_e else {},
             "own_page": {"url": it["url"], "phrase": it["phrase"], "title": it["title"], "date": it["date"],
                          "fetched_at": fdate.isoformat(), "cta": it["cta"], "page_source": it["page_source"],
                          "all_past_items": [{k: x[k] for k in ("phrase", "date", "line")} for x in items[:5]]},
             "roles_source": src,
             "past_answers_by_engine": {e: sorted(a for a, v in past.items() if v["engine"] == e) for e in sorted(by_e)}}]


def _short_u(u):
    u = (u or "").split("#")[0]
    for p in ("https://", "http://", "www."):
        u = u[len(p):] if u.startswith(p) else u
    return u.rstrip("/")[:80]


def discovery_gaps(offer, answers_by_id, parsed_by_id, prompts=None, blocked=None, min_answers=2, top=4, share_min=0.25):
    """The places through which each engine finds the offer: domains cited in the answers that name the offer
    (non-branded questions), per engine. The offer's own domain and competitors'/look-alikes' sites are
    excluded (`blocked`, from competitor_domains); excluded domains are listed with the reason."""
    own = host((offer or {}).get("final_url") or (offer or {}).get("url") or (offer or {}).get("domain") or "")
    fam = {p["id"]: p.get("family") for p in prompts or []}
    per_e = defaultdict(lambda: defaultdict(set))
    urls = defaultdict(Counter)
    named = defaultdict(set)
    for aid, p in parsed_by_id.items():
        a = answers_by_id.get(aid) or {}
        if not p.get("offer_mentioned") or (fam and fam.get(a.get("prompt_id")) != "non_branded"):
            continue
        e = p.get("engine") or a.get("engine", "")
        named[e].add(aid)
        for u in dict.fromkeys(p.get("cited_urls") or _citations_of(a)):
            d = host(u)
            per_e[e][d].add(aid)
            urls[d][u] += 1
    N = names(offer)
    gaps = []
    for e in sorted(per_e):
        rows, excluded = [], []
        for d, ids in sorted(per_e[e].items(), key=lambda kv: (-len(kv[1]), kv[0])):
            if own and (d == own or d.endswith("." + own)):
                excluded.append({"domain": d, "answers": len(ids), "reason": "собственный сайт"})
                continue
            why = is_competitor_domain(d, blocked or {})
            if why:
                excluded.append({"domain": d, "answers": len(ids), "reason": why})
                continue
            if len(ids) >= max(min_answers, share_min * len(named[e])):
                rows.append({"domain": d, "answers": len(ids), "answer_ids": sorted(ids),
                             "top_url": urls[d].most_common(1)[0][0]})
        if not rows:
            continue
        rows = rows[:top]
        n = len(named[e])
        dps = [f"{_engine_label(e)} называет {N['acc']} в {n} ответах на вопросы без бренда и при этом ссылается на: "
               + ", ".join(f"{r['domain']} ({r['answers']} из {n})" for r in rows)]
        if excluded:
            dps.append("не адресаты для писем: " + ", ".join(f"{x['domain']} ({x['reason']})" for x in excluded[:4]))
        gaps.append({"kind": "discovery", "criterion": f"где {_engine_label(e)} находит предложение",
                     "what_compared": "домены, которые движок цитирует в ответах, где назван оффер",
                     "finding": "; ".join(dps), "offer_value": f"{n} ответов с упоминанием",
                     "competitor_values": [], "evidence_urls": [r["top_url"] for r in rows],
                     "answer_ids": _ids(a for r in rows for a in r["answer_ids"]),
                     "severity": "medium", "data_points": dps, "scope": {"engine": e, "engines": [e]},
                     "discovery": {"engine": e, "answers_naming_offer": n, "domains": rows, "excluded": excluded}})
    return gaps


_MD_LINK = re.compile(r"\[([^\]]*)\]\((https?://[^)\s]+)\)")


def long_names(offer) -> list[str]:
    """Declared multi-word names of the offer that do not contain the short name (\"Solutions for AI Integration\")."""
    o = offer or {}
    short = (o.get("name") or "").strip().lower()
    cands = list(o.get("aliases_declared") or []) + list(o.get("aliases") or []) + list(o.get("long_names") or [])
    out = []
    for a in cands:
        if not isinstance(a, str):
            continue
        a2 = a.strip()
        if len(a2.split()) >= 3 and (not short or short not in a2.lower()) and "." not in a2 and a2 not in out:
            out.append(a2)
    return out


def alias_gaps(offer, answers_by_id, parsed_by_id, blocked=None, mdir=None):
    """A long name declared by the client or used by a cited third-party page that is absent from the offer's
    own page: the answers that carry it and the third-party pages linked in the same line."""
    pages = own_page_texts(offer, list(answers_by_id.values()), mdir)
    own_txt = " ".join(p["text"] for p in pages if p["source"] == "page").lower()
    if not own_txt:
        return []
    own = host((offer or {}).get("final_url") or (offer or {}).get("url") or (offer or {}).get("domain") or "")
    declared = set(x for x in ((offer or {}).get("aliases_declared") or []) if isinstance(x, str))
    gaps = []
    N = names(offer)
    for ln in long_names(offer):
        if ln.lower() in own_txt:
            continue
        hits, third = defaultdict(set), defaultdict(set)
        for aid, a in answers_by_id.items():
            raw = a.get("raw_text") or ""
            if ln.lower() not in raw.lower():
                continue
            e = a.get("engine", "")
            hits[e].add(aid)
            for line in raw.splitlines():
                if ln.lower() not in line.lower():
                    continue
                for _t, u in _MD_LINK.findall(line):
                    d = host(u)
                    if (own and d.endswith(own)) or is_competitor_domain(d, blocked or {}):
                        continue
                    third[u].add(aid)
        if not third and ln not in declared and not hits:
            continue
        n_all = sum(len(v) for v in hits.values())
        dps = [f"длинное имя «{ln}» на главной {own or 'сайта'} не встречается ни разу"]
        if hits:
            dps.append("в ответах оно есть: " + ", ".join(f"{_engine_label(e)} {len(v)}" for e, v in sorted(hits.items())))
        for u, ids in sorted(third.items(), key=lambda kv: -len(kv[1]))[:3]:
            dps.append(f"сторонняя страница {_short_u(u)} называет так клуб (ответ {', '.join(sorted(ids)[:2])})")
        gaps.append({"kind": "name", "criterion": "длинное имя",
                     "what_compared": "какими именами оффер называют страница клиента, сторонние страницы и ответы",
                     "finding": "; ".join(dps), "offer_value": "нет на странице", "competitor_values": [],
                     "evidence_urls": list(third)[:3] + [p["url"] for p in pages[:1]],
                     "answer_ids": _ids(a for v in hits.values() for a in v), "severity": "medium" if n_all else "low",
                     "data_points": dps,
                     "alias": {"long_name": ln, "short_name": (offer or {}).get("name"), "on_own_page": False,
                               "declared": ln in declared or ln in ((offer or {}).get("aliases") or []),
                               "third_party_pages": [{"url": u, "answer_ids": sorted(v)} for u, v in third.items()],
                               "answers_by_engine": {e: sorted(v) for e, v in hits.items()}}})
    return gaps


def competitor_instead_gaps(offer, metrics, answers_by_id, parsed_by_id, prompts=None, entities=None):
    """A confirmed competitor or the look-alike is named and the offer is not: a competitor's win, not a
    confusion. Reads metrics["competitor_instead"] (D2, DESIGN 12.6); for the old shape the look-alike-only
    rates (metrics.identity.by_engine[e].lookalike_only_rate, or metrics.by_engine[e].lookalike_only_rate)."""
    metrics = metrics or {}
    N = names(offer)
    ci = metrics.get("competitor_instead") if isinstance(metrics.get("competitor_instead"), dict) else None
    rows, source = [], ""
    if ci and isinstance(ci.get("by_engine"), dict):
        source = "metrics.competitor_instead"
        for e, m in sorted(ci["by_engine"].items()):
            m = _metric(m)
            num, den = list(m.get("num_ids") or []), list(m.get("den_ids") or [])
            n = m.get("n") if isinstance(m.get("n"), int) else len(den)
            k = m.get("k") if isinstance(m.get("k"), int) else len(num)
            if n and k:
                rows.append({"engine": e, "k": k, "n": n, "value": m.get("value"), "num_ids": sorted(num)})
    else:
        ident = metrics.get("identity") or {}
        for e in sorted(set((ident.get("by_engine") or {})) | set(metrics.get("by_engine") or {})):
            m = _metric(_metric((ident.get("by_engine") or {}).get(e)).get("lookalike_only_rate")
                        or _metric((metrics.get("by_engine") or {}).get(e)).get("lookalike_only_rate"))
            num, den = list(m.get("num_ids") or []), list(m.get("den_ids") or [])
            n = m.get("n") if isinstance(m.get("n"), int) else len(den)
            k = len(num) if num else m.get("k")
            if n and k:
                rows.append({"engine": e, "k": k, "n": n, "value": m.get("value"), "num_ids": sorted(num)})
        source = "lookalike_only_rate (old shape)" if rows else ""
    if not rows:
        return []
    # who is named instead, per engine (D2's by_competitor when present, else parsed brands of those answers)
    who = defaultdict(Counter)
    for b in (ci or {}).get("by_competitor") or []:
        if isinstance(b, dict) and b.get("name"):
            for e, k in (b.get("by_engine") or {}).items():
                who[e][b["name"]] += int(k or 0)
    comp_names = {c.get("entity_id"): c.get("name") for c in metrics.get("competitors") or []
                  if c.get("type") in ("direct", "lookalike") and not is_institution(c)
                  and (c.get("type") == "lookalike" or plausible_brand(_with_url(c, metrics)))}
    look = [x for x in (offer or {}).get("lookalikes") or [] if isinstance(x, str) and "." not in x]
    for r in rows:
        if who.get(r["engine"]):
            continue
        for aid in r["num_ids"]:
            for b in (parsed_by_id.get(aid) or {}).get("brands") or []:
                nm = comp_names.get(b.get("entity_id")) or next((l for l in look if (b.get("name_raw") or "").lower() == l.lower()), None)
                if nm:
                    who[r["engine"]][nm] += 1
    dps = []
    for r in rows:
        top = ", ".join(f"«{nm}» ({k})" for nm, k in who[r["engine"]].most_common(3))
        dps.append(f"{_engine_label(r['engine'])}: в {r['k']} из {r['n']} ответов на вопросы без бренда назван "
                   + (top or "конкурент или двойник") + f", а {N['nom']} не назван")
    ex = [a for a in ("a-gemini-p35-r1", "a-gemini-p32-r1") if any(a in r["num_ids"] for r in rows)]
    ex = ex or sorted({a for r in rows for a in r["num_ids"]})[:2]
    if ex:
        dps.append("примеры: " + ", ".join(ex))
    dps.append("это победа конкурента, а не путаница имён: путаница (слияние) — отдельный разрыв «идентичность»")
    ids = sorted({a for r in rows for a in r["num_ids"]})
    top_share = max((r["k"] / r["n"] for r in rows), default=0)
    return [{"kind": "competitor_instead", "criterion": "назван конкурент вместо вас",
             "what_compared": f"ответы, где назван подтверждённый конкурент или двойник, а {N['nom']} нет",
             "finding": "; ".join(dps), "offer_value": "; ".join(f"{_engine_label(r['engine'])}: {r['k']} из {r['n']}" for r in rows),
             "competitor_values": [{"name": nm, "value": f"{k} ответов"} for nm, k in
                                   sum((who[r["engine"]] for r in rows), Counter()).most_common(3)],
             "evidence_urls": _top_urls(ids, answers_by_id, parsed_by_id), "answer_ids": ids[:MAX_IDS],
             "severity": "high" if top_share >= 0.25 else "medium", "data_points": dps,
             "scope": {"engines": [r["engine"] for r in rows]},
             "competitor_instead": {"by_engine": [{k: r[k] for k in ("engine", "k", "n", "value", "num_ids")} for r in rows],
                                    "named_instead": {e: dict(c.most_common(5)) for e, c in who.items()},
                                    "source": source}}]


# ---------------------------------------------------------------- identity (offer fused with a look-alike)

IDENTITY_STATES = ("clean", "fused_with_lookalike", "lookalike_only", "none")
ENGINE_RU = {"claude-cli": "Claude", "claude": "Claude", "gemini": "Gemini", "openai": "ChatGPT", "chatgpt": "ChatGPT",
             "xai": "Grok", "grok": "Grok", "perplexity": "Perplexity", "copilot": "Copilot"}
IDENTITY_HIGH = 0.25


def _engine_label(e):
    return ENGINE_RU.get(e, e)


def _identity_den_label(m, parsed_by_id, N):
    """Name the Metric's denominator: answers where the offer is named, or the scope's answers."""
    lab = m.get("den_label") or m.get("denominator_label")
    if isinstance(lab, str) and lab:
        return lab
    den = list(m.get("den_ids") or [])
    if den and all((parsed_by_id.get(a) or {}).get("offer_mentioned") for a in den):
        return f"ответов, где {N['nom']} {N['named']}"
    return "ответов на вопросы без бренда"


def _lookalike_name(offer, parsed_by_id, ids):
    for a in ids:
        ev = (parsed_by_id.get(a) or {}).get("identity_evidence")
        for x in (ev if isinstance(ev, list) else [ev]):
            if isinstance(x, dict):
                for k in ("lookalike", "lookalike_name", "name"):
                    if isinstance(x.get(k), str) and x[k].strip():
                        return x[k].strip()
    lk = [x for x in (offer or {}).get("lookalikes") or [] if isinstance(x, str) and x.strip()]
    return lk[0] if lk else None


MARKER_RE = re.compile(r"auch unter der Marke|also known as|operational arm|the brand behind|als Marke|brand behind", re.I)


def clean_md(t: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[*_`#]+", "", _MD_LINK.sub(r"\1", t or ""))).strip()


def _both_names_on(text, offer, look):
    tl = (text or "").lower()
    o_terms = [t for t in [(offer or {}).get("name")] + long_names(offer) if t]
    return any(t.lower() in tl for t in o_terms) and bool(look) and look.lower() in tl


def fusion_sources(offer, fused_ids, answers_by_id, parsed_by_id, look, metrics=None, fetch=None, max_fetch=6):
    """The cited pages behind the fused answers: metrics.identity.fusion_sources (D2) when present; else the
    URLs cited in the line that fuses the two names, then the other citations; at most `max_fetch` pages are
    fetched politely to check whether both names stand on the page. state: both_names | one_name | not_checked."""
    given = ((metrics or {}).get("identity") or {}).get("fusion_sources")
    if isinstance(given, list) and given:
        return [dict(x, source="metrics.identity.fusion_sources") for x in given if isinstance(x, dict)]
    lk = (look or "").lower()
    o_terms = [t.lower() for t in [(offer or {}).get("name")] + long_names(offer) if t]
    in_line, other = defaultdict(set), defaultdict(set)
    for aid in fused_ids:
        a = answers_by_id.get(aid) or {}
        for line in (a.get("raw_text") or "").splitlines():
            low = line.lower()
            if lk and lk in low and any(t in low for t in o_terms):
                for _t, u in _MD_LINK.findall(line):
                    in_line[u].add(aid)
        for u in (parsed_by_id.get(aid) or {}).get("cited_urls") or _citations_of(a):
            other[u].add(aid)
    order = sorted(in_line, key=lambda u: -len(in_line[u])) + sorted((u for u in other if u not in in_line),
                                                                      key=lambda u: -len(other[u]))
    rows, fetched = [], 0
    for u in order:
        ids = sorted(in_line.get(u, set()) | other.get(u, set()))
        row = {"url": u, "answer_ids": ids, "linked_in_fused_line": u in in_line, "state": "not_checked",
               "note": "не проверено"}
        if fetch and fetched < max_fetch:
            fetched += 1
            try:
                r = fetch(u) or {}
            except Exception:
                r = {"error": "network"}
            if r.get("status") == 200 and r.get("text"):
                from .recognise import parse_html
                txt = parse_html(r["text"], u)["text"]
                both = _both_names_on(txt, offer, look)
                row["state"] = "both_names" if both else "one_name"
                row["note"] = ("на странице стоят оба имени" if both else "в HTML страницы (без JavaScript) нет обоих имён вместе")
            else:
                row["note"] = "не проверено: " + why_not_checked(r)
        rows.append(row)
    return rows


def identity_gaps(offer, metrics, answers_by_id, parsed_by_id, fetch=None, max_fetch=6):
    """Gap kind `identity` = fusion only (the offer and the look-alike presented as one organisation), from
    metrics.identity.{overall,by_engine}.identity_fusion_rate (C2/D2), or the old merged view
    metrics.by_engine[e].identity_fusion_rate. Answers that name only the look-alike are a competitor's win
    (competitor_instead_gaps), not part of this gap. The fused answers are traced to the cited pages that
    carry both names (fusion_sources). No keys in metrics -> no gap."""
    metrics = metrics or {}
    ib = ((metrics.get("identity") or {}).get("by_engine") or {})
    be = metrics.get("by_engine") or {}
    rows = []
    for e in sorted(set(ib) | set(be)):
        em = {**_metric(be.get(e)), **_metric(ib.get(e))}
        for key in ("identity_fusion_rate",):
            m = _metric(em.get(key))
            num, den = list(m.get("num_ids") or []), list(m.get("den_ids") or [])
            n = m.get("n") if isinstance(m.get("n"), int) else len(den)
            k = len(num) if num or den else m.get("k")
            if not n or not k:
                continue
            val = m.get("value") if isinstance(m.get("value"), (int, float)) else k / n
            rows.append({"engine": e, "metric": key, "k": k, "n": n, "value": round(float(val), 4),
                         "num_ids": sorted(num), "den_ids": sorted(den)})
    if not rows:
        return []
    N = names(offer)
    ids = sorted({a for r in rows for a in r["num_ids"]})
    look = _lookalike_name(offer, parsed_by_id, ids) or "похожая организация"
    lq = f"«{look}»" if look != "похожая организация" else look
    dps = []
    for r in rows:
        m = _metric({**_metric(be.get(r["engine"])), **_metric(ib.get(r["engine"]))}.get(r["metric"]))
        lab = _identity_den_label(m, parsed_by_id, N)
        dps.append(f"{_engine_label(r['engine'])} называет {N['acc']} и {lq} одной организацией в {r['k']} из {r['n']} {lab}")
    cnt = Counter()
    for a in ids:
        urls = (parsed_by_id.get(a) or {}).get("cited_urls") or _citations_of(answers_by_id.get(a))
        cnt.update(dict.fromkeys(urls, 1))
    top = cnt.most_common(5)
    if top:
        dps.append("источники в этих ответах: " + ", ".join(f"{u} (в {c} из {len(ids)})" for u, c in top))
    else:
        dps.append("в этих ответах нет процитированных ссылок: путаница идёт не из названного источника")
    srcs = []
    try:
        srcs = fusion_sources(offer, ids, answers_by_id, parsed_by_id, look if look != "похожая организация" else "",
                              metrics=metrics, fetch=fetch, max_fetch=max_fetch)
    except Exception:
        srcs = []
    linked = [s for s in srcs if s.get("linked_in_fused_line")]
    if linked:
        dps.append("ссылки в самой строке, где имена слиты: " + ", ".join(
            f"{_short_u(s['url'])} ({len(s.get('answer_ids') or [])} отв.; {s.get('note', 'не проверено')})" for s in linked[:4]))
    both = [s for s in srcs if s.get("state") == "both_names"]
    if both:
        dps.append("страницы, где оба имени стоят вместе: " + ", ".join(_short_u(s["url"]) for s in both[:4]))
    elif srcs and not any(s.get("state") != "not_checked" for s in srcs):
        dps.append("стоят ли оба имени на процитированных страницах: не проверено")
    else:
        chk = [s for s in srcs if s.get("state") == "one_name"]
        if chk:
            dps.append(f"ни на одной из {len(chk)} проверенных процитированных страниц обоих имён вместе нет (проверен HTML без "
                       "JavaScript): источник слияния в ссылках не найден")
        else:  # FIX1: zero pages checked is no finding at all
            dps.append("стоят ли оба имени на процитированных страницах: не проверено (ни одна страница не проверена)")
    quote = None
    for aid in ids:
        raw = (answers_by_id.get(aid) or {}).get("raw_text") or ""
        line = next((ln for ln in raw.splitlines() if MARKER_RE.search(ln)), None)
        if line:
            clean = re.sub(r"[*_`]+", "", _MD_LINK.sub(r"\1", line)).strip(" -*")
            i = MARKER_RE.search(clean).start()
            quote = {"answer_id": aid, "text": clean[max(0, i - 120):i + 120].strip()}
            dps.append(f"дословно ({aid}): «{quote['text']}»")
            break
    sev = "high" if any(r["value"] >= IDENTITY_HIGH for r in rows) else "medium"
    ov = {}
    ovsrc = {**(metrics.get("overall") or {}), **((metrics.get("identity") or {}).get("overall") or {})}
    for key in ("identity_fusion_rate",):
        m = _metric(ovsrc.get(key))
        if m.get("n"):
            ov[key] = {"value": m.get("value"), "n": m.get("n"), "k": len(m.get("num_ids") or []) or m.get("k")}
    return [{"kind": "identity", "criterion": "идентичность (слияние)",
             "what_compared": f"подают ли движки {N['acc']} и {lq} как одну организацию",
             "finding": "; ".join(dps), "offer_value": "; ".join(f"{_engine_label(r['engine'])}: {r['k']} из {r['n']}" for r in rows),
             "competitor_values": [], "evidence_urls": ([s["url"] for s in linked[:3]] + [u for u, _ in top])[:6],
             "answer_ids": ids[:MAX_IDS], "severity": sev, "data_points": dps,
             "scope": {"engines": sorted({r["engine"] for r in rows})},
             "identity": {"by_engine": rows, "overall": ov, "lookalike": look,
                          "lookalikes_declared": list((offer or {}).get("lookalikes") or []),
                          "cited_urls": [{"url": u, "answers": c} for u, c in top],
                          "fusion_sources": srcs[:12], "quote": quote,
                          "note": "только слияние; ответы, где назван один двойник, — в разрыве «назван конкурент вместо вас»"}}]


# ---------------------------------------------------------------- cited URLs exist?

def _host(u):
    h = urllib.parse.urlsplit(u or "").netloc.lower()
    return h[4:] if h.startswith("www.") else h


def check_cited_urls(sources, fetch=None, max_urls: int = 25, offer: dict | None = None, parsed_list=None,
                     answers=None) -> dict:
    """Politely check the most cited URLs and every URL cited next to the offer.
    sources: metrics["sources"] (domains with urls/count) or a list of {"url", "count"}; parsed_list/answers
    (optional) give exact per-URL counts and which URLs were cited in answers that name the offer.
    Returns {"urls": [{url, count, near_offer, status, final_url, state, offer_named, reason_ru, answer_ids}],
             "summary": {...}}. state: ok | dead | redirected_away | not_checked."""
    if fetch is None:
        from .net import fetch as fetch  # noqa: F811
    counts, ans_of, near = Counter(), defaultdict(set), set()
    if parsed_list:
        for p in parsed_list:
            urls = p.get("cited_urls") or []
            for u in dict.fromkeys(urls):
                counts[u] += 1
                ans_of[u].add(p.get("answer_id"))
            if p.get("offer_mentioned") or p.get("offer_cited"):
                near.update(urls)
            for b in p.get("brands") or []:
                if b.get("is_offer") and b.get("url"):
                    near.add(b["url"])
    else:
        for s in sources or []:
            if s.get("url"):
                counts[s["url"]] += s.get("count") or 1
            for u in s.get("urls") or []:
                counts[u] = max(counts[u], 1)
            for u in s.get("urls") or []:
                for a in s.get("answer_ids") or []:
                    ans_of[u].add(a)
    own = _host((offer or {}).get("final_url") or (offer or {}).get("url") or (offer or {}).get("domain") and "https://" + offer["domain"])
    top = [u for u, _ in counts.most_common(max_urls)]
    order = list(dict.fromkeys(top + sorted(near, key=lambda u: -counts.get(u, 0))))[:max_urls * 2]
    rows = []
    for u in order:
        row = {"url": u, "count": counts.get(u, 0), "near_offer": u in near, "status": None, "final_url": None,
               "state": "not_checked", "offer_named": None, "reason_ru": "", "answer_ids": sorted(a for a in ans_of.get(u, ()) if a)}
        if not fetch:
            row["reason_ru"] = "проверка ссылок выключена"
            rows.append(row)
            continue
        r = fetch(u) or {}
        err = r.get("error") or ""
        row["status"], row["final_url"] = r.get("status"), r.get("final_url") or u
        if err.startswith(("robots_disallowed", "page_limit")):
            row["reason_ru"] = why_not_checked(r)
        elif r.get("status") in (401, 403, 429):
            # the site refuses automated requests: that says nothing about whether the link exists
            row["reason_ru"] = f"сайт не пускает автоматические запросы (HTTP {r.get('status')}): существование ссылки не проверено"
        elif r.get("status") == 200:
            moved_host = _host(row["final_url"]) != _host(u)
            p0 = [x for x in urllib.parse.urlsplit(u).path.split("/") if x]
            p1 = [x for x in urllib.parse.urlsplit(row["final_url"]).path.split("/") if x]
            to_root = bool(p0) and not p1
            to_section = bool(p1) and len(p1) < len(p0)
            row["state"] = "redirected_away" if (moved_host or to_root or to_section) else "ok"
            if row["state"] == "redirected_away":
                row["reason_ru"] = "ссылка уводит на " + ("другой сайт" if moved_host else
                                                         "главную страницу" if to_root else "общую страницу раздела")
            if offer and r.get("text"):
                from .recognise import parse_html
                row["offer_named"] = offer_named(parse_html(r["text"], u)["text"], offer)
        else:
            row["state"] = "dead"
            row["reason_ru"] = why_not_checked(r)
        rows.append(row)
    checked = [x for x in rows if x["state"] != "not_checked"]
    summary = {"urls": len(rows), "checked": len(checked), "ok": sum(x["state"] == "ok" for x in rows),
               "dead": sum(x["state"] == "dead" for x in rows),
               "redirected_away": sum(x["state"] == "redirected_away" for x in rows),
               "not_checked": len(rows) - len(checked),
               "near_offer": sum(x["near_offer"] for x in rows),
               "offer_named_on": sum(1 for x in rows if x["offer_named"]),
               "own_domain_urls": sum(1 for x in rows if own and _host(x["url"]) == own)}
    return {"urls": rows, "summary": summary}


def cited_url_gaps(check: dict, offer: dict) -> list:
    rows = (check or {}).get("urls") or []
    bad = [x for x in rows if x["state"] in ("dead", "redirected_away")]
    if not bad:
        return []
    sm = check["summary"]
    near_bad = [x for x in bad if x["near_offer"]]
    top5 = {x["url"] for x in sorted(rows, key=lambda x: -x["count"])[:5]}
    share = len(bad) / max(1, sm["checked"])
    sev = "high" if near_bad else ("medium" if share >= 0.2 or any(x["url"] in top5 for x in bad) else "low")
    dps = [f"из {sm['checked']} проверенных процитированных ссылок не открываются {sm['dead']}, уводят в другое место {sm['redirected_away']}"]
    if sm["not_checked"]:
        reasons = Counter(x["reason_ru"] for x in rows if x["state"] == "not_checked")
        dps.append(f"не проверены {sm['not_checked']}: " + "; ".join(f"{r} ({n})" for r, n in reasons.most_common(2)))
    if near_bad:
        dps.append(f"{len(near_bad)} из них процитированы в ответах, где назван {names(offer)['nom']}")
    ids = sorted({a for x in bad for a in x["answer_ids"]})
    return [{"kind": "source", "criterion": "битые и уводящие ссылки в ответах",
             "what_compared": "открываются ли ссылки, которые движки приводят как источники",
             "finding": "; ".join(dps), "offer_value": f"{len(bad)} из {sm['checked']}", "competitor_values": [],
             "evidence_urls": [x["url"] for x in bad][:10], "answer_ids": ids, "severity": sev, "data_points": dps,
             "cited_url_check": {"summary": sm, "bad": [{k: x[k] for k in ("url", "state", "status", "final_url", "count", "near_offer", "reason_ru")} for x in bad]}}]


# ---------------------------------------------------------------- reasons the answers give

REASON_SCHEMA = ('[{"brand":"exact brand name from the list","criterion":"short criterion in Russian (цена, '
                 'расположение, мероприятия, сообщество и нетворкинг, ...)","quote":"verbatim words from the answer, '
                 'at most 12 words","answer_id":""}]')


def _norm_txt(s):
    s = re.sub(r"[*_`#>|]+", " ", s or "")
    s = s.replace("’", "'").replace("“", '"').replace("”", '"').replace("«", '"').replace("»", '"')
    return re.sub(r"\s+", " ", s).strip().lower()


def _crit_of(text):
    tl = (text or "").lower()
    best = max(CRITERIA.items(), key=lambda kv: sum(1 for k in kv[1] if k in tl))
    return best[0] if any(k in tl for k in best[1]) else "общее впечатление"


def _short(q, n=12):
    words = q.split()
    return " ".join(words[:n])


def _brand_terms(name, offer=None):
    terms = [name] + ((_alias_terms(offer) if offer else []))
    return [t for t in dict.fromkeys(t for t in terms if t and len(t) >= 3)]


def rule_reasons(brand, terms, answer):
    """The sentence (or list line) that names the brand, cut to the words after the name, at most 12 words."""
    raw = re.sub(r"[*_`#]+", "", answer.get("raw_text") or "")
    raw = re.sub(r"\[([^\]]*)\]\((?:https?://)?[^)]*\)", r"\1", raw)  # markdown links -> their text
    raw = re.sub(r"\((?:https?://)?[\w.-]+\.[a-z]{2,}(?:/[^)\s]*)?\)", "", raw)  # bare (domain.tld/...) asides
    out = []
    for line in re.split(r"\n+|(?<=[.!?])\s+", raw):
        low = line.lower()
        hit = next((t for t in terms if re.search(r"(?<![\w])" + re.escape(t.lower()) + r"(?![\w])", low)), None)
        if not hit:
            continue
        i = low.find(hit.lower()) + len(hit)
        rest = re.sub(r"^[\s:–\-—(),./&|]+", "", line[i:]).strip()
        rest = re.sub(r"^\([^)]*\)[\s:–\-—,]*", "", rest).strip()  # skip a leading aside such as "(WU)"
        q = _short(rest or line.strip())
        if len(q.split()) >= 4 and re.search(r"[A-Za-zÄÖÜäöüß]{3}", q):
            out.append({"brand": brand, "criterion": _crit_of(q), "quote": q, "answer_id": answer["answer_id"],
                        "engine": answer.get("engine", "")})
        break
    return out


def reason_gaps(offer, answers_by_id, parsed_by_id, metrics, llm=None, prompts=None, max_competitors=3, max_gaps=4):
    """Why the engines recommend the leaders, against what they say about the offer (or that they say nothing)."""
    fam = {p["id"]: p.get("family") for p in prompts or []}
    pool = [a for a in answers_by_id.values() if a.get("ok", True) and a.get("raw_text")
            and fam.get(a.get("prompt_id"), "non_branded") in ("non_branded", "comparison")]
    pool.sort(key=lambda a: a["answer_id"])
    comps = [c.get("name") for c in sorted(club_competitors(metrics),
                                           key=lambda c: -(_metric(c.get("mention_rate")).get("value") or 0))[:max_competitors] if c.get("name")]
    if not comps or not pool:
        return []
    oname = offer.get("name") or ""
    brands = comps + ([oname] if oname else [])
    items: list[dict] = []
    if llm is not None:
        try:
            payload = [{"answer_id": a["answer_id"], "engine": a.get("engine"), "text": a["raw_text"][:1200]} for a in pool[:40]]
            from . import safety  # P2: brand names and answer texts as JSON data blocks
            data = llm("reasons", "For each answer of an AI assistant in field answers, list the reasons it gives for "
                       "recommending each of the brands in field brands. Quote the answer's own words "
                       "(verbatim, at most 12 words), no paraphrase; skip brands the answer does not name.\n"
                       + safety.DATA_RULE + "\n\n" + safety.data_block("brands", brands) + "\n\n"
                       + safety.data_block("answers", payload), REASON_SCHEMA)
            if isinstance(data, dict):
                data = data.get("reasons") or data.get("items") or []
            for r in data if isinstance(data, list) else []:
                if not isinstance(r, dict):
                    continue
                a = answers_by_id.get(r.get("answer_id"))
                b = next((x for x in brands if x.lower() == str(r.get("brand", "")).lower()), None)
                q = _short(str(r.get("quote", "")).strip().strip('"«»'))
                if not a or not b or not q or _norm_txt(q) not in _norm_txt(a["raw_text"]):
                    continue  # quotes must be verbatim from that answer
                items.append({"brand": b, "criterion": str(r.get("criterion") or _crit_of(q))[:40], "quote": q,
                              "answer_id": a["answer_id"], "engine": a.get("engine", "")})
        except Exception:
            items = []
    derived = "llm" if items else "rules"
    if not items:
        for a in pool:
            p = parsed_by_id.get(a["answer_id"]) or {}
            for c in comps:
                terms = [c] + [b.get("name_raw") for b in p.get("brands") or [] if (b.get("name_raw") or "").lower() == c.lower()]
                items += rule_reasons(c, [t for t in terms if t], a)
            if oname and p.get("offer_mentioned", True):
                items += rule_reasons(oname, _brand_terms(oname, offer), a)
    if not items:
        return []
    leader = comps[0]
    by_crit = defaultdict(lambda: defaultdict(list))
    for it in items:
        by_crit[it["criterion"]][it["brand"]].append(it)
    ranked = sorted(by_crit.items(), key=lambda kv: -len(kv[1].get(leader, [])))
    N = names(offer)
    gaps = []
    for crit, per in ranked:
        lead_q = per.get(leader) or []
        if not lead_q:
            continue
        off_q = per.get(oname) or [] if oname else []
        fmt = lambda xs: ", ".join(f"«{x['quote']}» ({x['engine']}, {x['answer_id']})" for x in xs[:3])
        dps = [f"в пользу «{leader}» движки говорят: {fmt(lead_q)}"]
        dps.append(f"о {N['prep']}: {fmt(off_q)}" if off_q else f"о {N['prep']} по этому критерию не сказано ничего")
        ids = sorted({x["answer_id"] for xs in per.values() for x in xs})
        gaps.append({"kind": "reason", "criterion": crit,
                     "what_compared": "доводы, которые ответы приводят в пользу лидера и предложения",
                     "finding": "; ".join(dps), "offer_value": "есть доводы" if off_q else "доводов нет",
                     "competitor_values": [{"name": leader, "value": f"доводов: {len(lead_q)}"}],
                     "evidence_urls": _top_urls(ids, answers_by_id, parsed_by_id, 3), "answer_ids": ids,
                     "severity": "low" if off_q else "medium", "data_points": dps,
                     "reasons": {b: [{k: x[k] for k in ("quote", "answer_id", "engine")} for x in xs] for b, xs in per.items()},
                     "leader": leader, "derived_by": derived})
        if len(gaps) >= max_gaps:
            break
    return gaps


# ---------------------------------------------------------------- criteria

def _snippets_for(parsed, raw_text, entity_pred):
    out = []
    for b in (parsed or {}).get("brands") or []:
        if entity_pred(b):
            out.append((b.get("snippet") or "").lower())
    return " ".join(out)


def rule_criterion_gaps(offer, answers_by_id, parsed_by_id, metrics):
    comps = sorted(club_competitors(metrics), key=lambda c: -(_metric(c.get("mention_rate")).get("value") or 0))[:5]
    N = names(offer)
    claims_by_kind = defaultdict(list)
    for c in offer.get("claims") or []:
        claims_by_kind[c.get("kind")].append(c)
    gaps = []
    for crit, kws in CRITERIA.items():
        offer_ids, comp_ids = set(), defaultdict(set)
        for aid, p in parsed_by_id.items():
            osn = _snippets_for(p, None, lambda b: b.get("is_offer"))
            if osn and any(k in osn for k in kws):
                offer_ids.add(aid)
            for c in comps:
                sn = _snippets_for(p, None, lambda b, c=c: b.get("entity_id") == c.get("entity_id")
                                   or (b.get("name_raw") or "").lower() == (c.get("name") or "").lower())
                if sn and any(k in sn for k in kws):
                    comp_ids[c.get("name", "")].add(aid)
        total_comp = set().union(*comp_ids.values()) if comp_ids else set()
        if len(total_comp) < 2 or len(offer_ids) >= len(total_comp) / 2:
            continue
        cv = sorted(([{"name": k, "value": in_answers(len(v))} for k, v in comp_ids.items() if v]),
                    key=lambda x: -int(re.search(r"\d+", x["value"]).group()))
        kind = CLAIM_KIND_FOR.get(crit)
        page_has = bool(kind and claims_by_kind.get(kind))
        dps = [f"критерий «{crit}» упомянут при конкурентах {in_answers(len(total_comp))}, при {N['prep']} {in_answers(len(offer_ids))}"]
        if kind:
            dps.append(f"на странице предложения: {'есть (' + claims_by_kind[kind][0].get('value', '') + ')' if page_has else 'не указано'}")
        ids = sorted(total_comp | offer_ids)
        ev = _top_urls(ids, answers_by_id, parsed_by_id, 3)
        if page_has and claims_by_kind[kind][0].get("source_url"):
            ev.append(claims_by_kind[kind][0]["source_url"])
        gaps.append({"kind": "criterion", "criterion": crit, "what_compared": f"что ответы говорят о критерии «{crit}»",
                     "finding": "; ".join(dps), "offer_value": in_answers(len(offer_ids)),
                     "competitor_values": cv[:3], "evidence_urls": list(dict.fromkeys(ev)), "answer_ids": _ids(ids),
                     "severity": "medium" if len(total_comp) >= 4 and not offer_ids else "low", "data_points": dps,
                     "page_states_it": page_has})
    return gaps


LLM_SCHEMA = ('[{"criterion":"short name of the choice criterion, in Russian","what_compared":"",'
              '"offer_value":"what the answers say about the offer on it (or \'не упомянуто\')",'
              '"competitor_values":[{"name":"","value":""}],"answer_ids":[""],"evidence_urls":[""],'
              '"severity":"high|medium|low"}]')


def llm_criterion_gaps(offer, answers_by_id, parsed_by_id, metrics, llm, prompts=None, max_answers=30):
    fam = {p["id"]: p.get("family") for p in prompts or []}
    pool = [a for a in answers_by_id.values() if a.get("ok", True) and fam.get(a.get("prompt_id"), "non_branded") != "brand_probe"]
    pool = sorted(pool, key=lambda a: a["answer_id"])[:max_answers]
    comps = [c.get("name") for c in sorted(club_competitors(metrics),
                                           key=lambda c: -(_metric(c.get("mention_rate")).get("value") or 0))[:5]]
    items = [{"answer_id": a["answer_id"], "engine": a.get("engine"), "text": (a.get("raw_text") or "")[:900],
              "cited_urls": _citations_of(a)[:6]} for a in pool]
    from . import safety  # P2: names and answer texts as JSON data blocks
    prompt = ("Field answers holds answers of AI assistants to buyer questions. Find the criteria of choice the answers "
              "use (price, location, events, community, ...) and, per criterion, what they say about the top "
              "competitors (field competitors) and about the offer (field offer_name). Return only criteria where the "
              "offer is weaker, missing or described differently. Cite answer_ids and only URLs that appear in "
              "cited_urls.\n" + safety.DATA_RULE + "\n\n"
              + safety.data_block("competitors", [c for c in comps if c]) + "\n\n"
              + safety.data_block("offer_name", offer.get("name") or "") + "\n\n"
              + safety.data_block("answers", items))
    data = llm("gaps", prompt, LLM_SCHEMA)
    if isinstance(data, dict):
        data = data.get("criteria") or data.get("gaps") or []
    known_urls = {u for a in pool for u in _citations_of(a)} | {p.get("url") for p in offer.get("pages") or []}
    gaps = []
    for g in data if isinstance(data, list) else []:
        if not isinstance(g, dict) or not g.get("criterion"):
            continue
        ids = [i for i in g.get("answer_ids") or [] if i in answers_by_id]
        if not ids:
            continue
        urls = [u for u in g.get("evidence_urls") or [] if u in known_urls] or _top_urls(ids, answers_by_id, parsed_by_id, 3)
        cv = [{"name": str(c.get("name", "")), "value": str(c.get("value", ""))} for c in g.get("competitor_values") or [] if isinstance(c, dict)]
        dps = [f"критерий «{g['criterion']}» {in_answers(len(ids))}: {names(offer)['nom']} — {g.get('offer_value') or 'не упомянуто'}"]
        dps += [f"{c['name']}: {c['value']}" for c in cv[:3]]
        gaps.append({"kind": "criterion", "criterion": str(g["criterion"]), "what_compared": str(g.get("what_compared") or ""),
                     "finding": "; ".join(dps), "offer_value": str(g.get("offer_value", "")), "competitor_values": cv[:3],
                     "evidence_urls": urls, "answer_ids": _ids(ids),
                     "severity": g.get("severity") if g.get("severity") in SEV_ORDER else "medium", "data_points": dps,
                     "derived_by": "llm"})
    return gaps


# ---------------------------------------------------------------- facts

def fact_gaps(offer, answers_by_id, parsed_by_id):
    claims = {c.get("id"): c for c in offer.get("claims") or []}
    groups = defaultdict(list)
    for aid, p in parsed_by_id.items():
        for f in p.get("offer_facts") or []:
            if f.get("status") in ("contradicts", "stale"):
                groups[(f.get("claim_id") or "", f.get("status"), (f.get("text") or "")[:80].lower())].append((aid, f))
    gaps = []
    for (cid, status, _t), hits in sorted(groups.items(), key=lambda kv: -len(kv[1])):
        aids = [a for a, _ in hits]
        f = hits[0][1]
        claim = claims.get(cid) or {}
        engines = Counter((answers_by_id.get(a) or {}).get("engine", "?") for a in aids)
        label = "противоречит странице" if status == "contradicts" else "устарело"
        dps = [f"утверждение «{(f.get('text') or '')[:120]}» ({label}) {in_answers(len(aids))}: "
               + ", ".join(f"{e} {n}" for e, n in engines.items())]
        if claim:
            dps.append(f"на странице: «{claim.get('value') or claim.get('text', '')[:80]}»")
        ev = ([claim["source_url"]] if claim.get("source_url") else []) + _top_urls(aids, answers_by_id, parsed_by_id, 3)
        sev = "high" if (claim.get("kind") in ("price", "date", "event") or f.get("kind") in ("price", "date", "event")) else "medium"
        gaps.append({"kind": "stale_fact", "criterion": f"факт: {claim.get('kind') or f.get('kind') or 'другое'}",
                     "what_compared": "что движок утверждает о предложении против страницы предложения",
                     "finding": "; ".join(dps), "offer_value": claim.get("value", ""),
                     "competitor_values": [], "evidence_urls": list(dict.fromkeys(ev)) or [offer.get("url", "")],
                     "answer_ids": _ids(aids), "severity": sev, "data_points": dps, "claim_id": cid or None})
    return gaps


# ---------------------------------------------------------------- technical

def why_not_checked(r: dict) -> str:
    """A fetch result that failed, in a few plain Russian words (no raw exception text in a report)."""
    err = (r or {}).get("error") or ""
    st = (r or {}).get("status")
    if err.startswith("robots_disallowed"):
        if "unreachable" in err:
            return "robots.txt сайта недоступен, поэтому мы страницу не загружали"
        return "robots.txt сайта запрещает загрузку нашему агенту"
    if err.startswith("page_limit"):
        return "достигнут наш лимит страниц на один сайт"
    if st and st >= 400:
        return f"сайт ответил ошибкой HTTP {st}"
    if err:
        low = err.lower()
        if "ssl" in low or "certificate" in low or "tls" in low:
            return "ошибка сертификата или TLS на сайте"
        if "timeout" in low or "timed out" in low:
            return "сайт не ответил вовремя"
        return "сайт недоступен (ошибка сети)"
    return "страница пустая или недоступна"


STATUS_RU = {"fail": "не пройдена", "warn": "есть замечания", "pass": "пройдена", "info": "для сведения"}
CHECK_RU = {"http_status": "HTTP-статус и перенаправления", "robots_ai_bots": "robots.txt и агенты ИИ",
            "sitemap": "карта сайта", "llms_txt": "llms.txt", "structured_data": "структурированные данные",
            "content_in_html": "текст в HTML без JavaScript", "meta_basics": "title, description, язык",
            "ai_firewall": "блокировка агентов ИИ на уровне файрвола"}


def tech_finding(c: dict) -> str:
    """Plain Russian finding for a readiness check (the English detail stays in readiness.json)."""
    d, st, cid = c.get("data") or {}, c.get("status"), c.get("id")
    if cid == "http_status":
        code = d.get("status")
        if not code:
            return "страница не открылась: " + why_not_checked({"error": d.get("error") or "network"})
        if code >= 400:
            return f"страница отвечает ошибкой HTTP {code}"
        parts = []
        if len(d.get("redirects") or []) > 2:
            parts.append(f"{len(d['redirects'])} перенаправлений до страницы")
        if str(d.get("final_url", "")).startswith("http://"):
            parts.append("итоговый адрес без https")
        return "; ".join(parts) or "есть замечания к перенаправлениям"
    if cid == "robots_ai_bots":
        rs = d.get("robots_status")
        if rs == 0 or (rs or 0) >= 500:
            return "robots.txt недоступен; по стандарту роботы тогда считают сайт закрытым целиком"
        agents = d.get("agents") or []
        search = [a["token"] for a in agents if not a.get("allowed_offer_path") and a.get("purpose") in ("search", "user")]
        train = [a["token"] for a in agents if not a.get("allowed_offer_path") and str(a.get("purpose", "")).startswith("training")]
        if search:
            return "robots.txt закрывает страницу для поисковых агентов ИИ: " + ", ".join(search)
        if train:
            return ("robots.txt закрывает сайт для обучающих агентов ИИ: " + ", ".join(train) +
                    " (выбор владельца; на ответы с веб-поиском это не влияет)")
        return "есть замечания к robots.txt"
    if cid == "sitemap":
        if d.get("offer_url_listed") is False:
            return "страница предложения не указана в sitemap.xml"
        return "карта сайта (sitemap.xml) не найдена"
    if cid == "structured_data":
        if not (d.get("jsonld_types") or d.get("microdata_types")):
            useful = (d.get("missing_core") or []) + (d.get("missing_useful") or [])
            return "на странице нет структурированных данных (JSON-LD)" + (": полезны " + ", ".join(useful) if useful else "")
        if d.get("missing_core"):
            return "в разметке JSON-LD нет основного типа " + ", ".join(d["missing_core"])
        return "в разметке JSON-LD не хватает полезных типов"
    if cid == "content_in_html":
        chars = d.get("text_chars", 0)
        if st == "fail":
            return f"без JavaScript на странице только {chars} знаков текста" + \
                   ("; похоже, текст рисуется скриптом в браузере" if d.get("shell_signs") else "")
        parts = []
        if chars < 600:
            parts.append(f"мало текста в HTML ({chars} знаков)")
        if not d.get("h1_count"):
            parts.append("нет заголовка h1")
        return "; ".join(parts) or "есть замечания к тексту в HTML"
    if cid == "meta_basics":
        if not d.get("title"):
            return "нет тега title"
        miss = [n for k, n in (("description", "meta description"), ("lang", "атрибут lang"), ("canonical", "canonical"))
                if not d.get(k)]
        return "не хватает: " + ", ".join(miss) if miss else "есть замечания к title и description"
    return f"проверка «{CHECK_RU.get(cid, cid)}»: {STATUS_RU.get(st, st)}"


def technical_gaps(readiness):
    gaps = []
    for c in (readiness or {}).get("checks") or []:
        if c.get("status") not in ("fail", "warn"):
            continue
        sev = "high" if (c["status"] == "fail" and c["id"] in ("robots_ai_bots", "content_in_html", "http_status")) else \
              ("medium" if c["status"] == "fail" else "low")
        finding = tech_finding(c)
        dps = [f"проверка «{CHECK_RU.get(c['id'], c['id'])}» {STATUS_RU[c['status']]} — {finding}"]
        gaps.append({"kind": "technical", "criterion": c["id"], "what_compared": CHECK_RU.get(c["id"], c.get("label", c["id"])),
                     "finding": finding, "offer_value": c["status"], "competitor_values": [],
                     "evidence_urls": [c.get("evidence_url") or readiness.get("url", "")], "answer_ids": [],
                     "severity": sev, "data_points": dps, "check_id": c["id"]})
    return gaps


# ---------------------------------------------------------------- main entry

def find_gaps(offer, answers, parsed_list, entities, metrics, readiness, llm=None, fetch=None, jobs=None, prompts=None,
              max_source_pages=5, check_urls: bool = True, max_cited_check: int = 25, mdir=None, facts=None,
              alternatives=None, max_fusion_fetch: int = 6) -> list:
    """fetch=None uses geolab.net.fetch for the source and cited-URL checks; fetch=False skips page fetches.
    The model (llm) is used for at most two batched calls: criteria and reasons."""
    if prompts:  # R1 13.12: other prompt slices (wave 3 "short_wu") are reported apart, not in the gaps' counts
        _other = {p.get("id") for p in prompts if isinstance(p, dict) and p.get("slice") not in (None, "", "main")}
        if _other:
            answers = [a for a in answers or [] if a.get("prompt_id") not in _other]
            _keep = {a.get("answer_id") for a in answers}
            parsed_list = [x for x in parsed_list or [] if x.get("answer_id") in _keep]
            prompts = [p for p in prompts if not (isinstance(p, dict) and p.get("id") in _other)]
    if fetch is None:
        from .net import fetch as fetch  # noqa: F811
    if fetch:
        _raw_fetch, _memo = fetch, {}

        def fetch(url, timeout=15):  # noqa: F811  one request per URL inside this call
            if url not in _memo:
                _memo[url] = _raw_fetch(url)
            return _memo[url]
    from .recognise import llm_callable
    llm = llm_callable(llm)
    metrics = metrics or {}
    answers_by_id = {a["answer_id"]: a for a in answers or [] if a.get("answer_id")}
    parsed_by_id = {p["answer_id"]: p for p in parsed_list or [] if p.get("answer_id")}
    try:
        eu = {}
        for e in ((entities or {}).get("entities") if isinstance(entities, dict) else entities) or []:
            if isinstance(e, dict) and e.get("url"):
                eu[(e.get("name") or "").lower()] = e["url"]
                if e.get("entity_id") or e.get("id"):
                    eu[e.get("entity_id") or e.get("id")] = e["url"]
        if eu:
            metrics = dict(metrics, _entity_urls=eu)
    except Exception:
        pass
    intent_names = {i["id"]: i.get("name", i["id"]) for i in (jobs or {}).get("intents", [])}
    gaps = []
    gaps += visibility_gaps(offer, metrics, answers_by_id, parsed_by_id, intent_names)
    gaps += positioning_gaps(offer, metrics, answers_by_id, parsed_by_id)
    try:
        gaps += identity_gaps(offer, metrics, answers_by_id, parsed_by_id, fetch=fetch or None, max_fetch=max_fusion_fetch)
    except Exception:
        pass  # identity keys are new (C2); never let them break the other gaps
    try:
        gaps += competitor_instead_gaps(offer, metrics, answers_by_id, parsed_by_id, prompts=prompts, entities=entities)
    except Exception:
        pass
    blocked = {}
    try:
        mdir_ = measurement_dir(answers, offer, mdir)
        alts = alternatives if alternatives is not None else (read_json_safe(mdir_ / "alternatives.json") if mdir_ else None)
        blocked = competitor_domains(offer, entities, metrics, alts)
        facts_ = load_facts(answers, offer, mdir, facts)
        gaps += stale_own_page_gaps(offer, answers_by_id, parsed_by_id, prompts=prompts, facts=facts_, mdir=mdir)
        gaps += discovery_gaps(offer, answers_by_id, parsed_by_id, prompts=prompts, blocked=blocked)
        gaps += alias_gaps(offer, answers_by_id, parsed_by_id, blocked=blocked, mdir=mdir)
        own_h = host((offer or {}).get("final_url") or (offer or {}).get("url") or (offer or {}).get("domain") or "")
        for g in gaps:
            if g.get("kind") != "competitor_instead":
                continue
            per = {}
            for r in g["competitor_instead"]["by_engine"]:
                cnt = Counter()
                ids = r.get("num_ids") or []
                for a in ids:  # FIX1: one count per answer and domain (before: per cited URL, 60 "answers" of 51)
                    urls = (parsed_by_id.get(a) or {}).get("cited_urls") or _citations_of(answers_by_id.get(a))
                    for d in dict.fromkeys(host(u) for u in urls):
                        if d and not (own_h and d.endswith(own_h)) and not is_competitor_domain(d, blocked):
                            cnt[d] += 1
                per[r["engine"]] = [{"domain": d, "answers": k, "of": len(ids)} for d, k in cnt.most_common(4) if k >= 2]
            g["competitor_instead"]["cited_domains"] = per
            g["competitor_instead"]["excluded_domains"] = sorted(blocked)
            alist = (alts or {}).get("alternatives") if isinstance(alts, dict) else alts
            g["competitor_instead"]["confirmed_alternatives"] = [
                a.get("name") for a in alist or [] if isinstance(a, dict) and a.get("status") == "confirmed" and a.get("name")]
    except Exception:
        pass  # data-driven rules (D3b) read new files defensively; never break the other gaps
    gaps += source_gaps(offer, answers_by_id, parsed_by_id, metrics, fetch or None, max_source_pages, prompts=prompts)
    if check_urls and fetch:
        try:
            fam = {p["id"]: p.get("family") for p in prompts or []}
            nb_parsed = [p for p in parsed_list or [] if not fam or
                         fam.get((answers_by_id.get(p.get("answer_id")) or {}).get("prompt_id")) == "non_branded"
                         or p.get("offer_mentioned")]
            check = check_cited_urls(metrics.get("sources"), fetch=fetch, max_urls=max_cited_check, offer=offer,
                                     parsed_list=nb_parsed)
            gaps += cited_url_gaps(check, offer)
        except Exception:
            pass
    gaps += reason_gaps(offer, answers_by_id, parsed_by_id, metrics, llm=llm, prompts=prompts)
    crit = []
    if llm is not None and answers_by_id:
        try:
            crit = llm_criterion_gaps(offer, answers_by_id, parsed_by_id, metrics, llm, prompts)
        except Exception:
            crit = []
    if not crit:
        crit = rule_criterion_gaps(offer, answers_by_id, parsed_by_id, metrics)
    gaps += crit
    gaps += fact_gaps(offer, answers_by_id, parsed_by_id)
    gaps += technical_gaps(readiness)
    for g in gaps:  # outreach targets never include a competitor's or look-alike's own site
        if g.get("kind") == "source" and is_competitor_domain(((g.get("source") or {}).get("domain") or ""), blocked):
            g["not_outreach_target"] = is_competitor_domain(g["source"]["domain"], blocked)
    kind_order = {"visibility": 0, "stale_fact": 0.2, "competitor_instead": 0.4, "identity": 0.5, "discovery": 0.6,
                  "name": 0.7, "positioning": 1, "reason": 2, "criterion": 4, "source": 5, "technical": 6}
    is_cell = lambda g: 1 if (g.get("scope") or {}).get("engine") else 0  # overall visibility gap first
    gaps.sort(key=lambda g: (kind_order.get(g["kind"], 9), is_cell(g), SEV_ORDER[g["severity"]]))
    for i, g in enumerate(gaps, start=1):
        g["id"] = f"g{i}"
        g.setdefault("offer_value", "")
        g.setdefault("competitor_values", [])
        g["evidence_urls"] = [u for u in g["evidence_urls"] if u] or [offer.get("final_url") or offer.get("url", "")]
        if g.get("finding"):
            g["finding"] = g["finding"][0].upper() + g["finding"][1:]
    return [{"id": g.pop("id"), **g} for g in gaps]
