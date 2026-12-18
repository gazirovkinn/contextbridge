"""Recognise the offer behind a URL (owner: B3).

recognise_offer(url, llm=None, fetch=None, out_dir=None) -> offer (DESIGN section 5, offer.json)

Fetches the offer URL and up to 3 more same-site pages chosen by link text (about, pricing,
events, offer), strips them to text with html.parser, then extracts the offer fields:
- with `llm` (signature of geolab.llm.call_json(purpose, prompt, schema_hint="")): one call;
  every claim the model returns must be found in the fetched text, otherwise it is dropped;
- with llm=None: rules over title, meta description, lang attribute, JSON-LD, og tags, text.
Names of individual people never go into claims, aliases or positioning (scrub_people).
"""
from __future__ import annotations

import datetime as _dt
import json
import re
import urllib.parse
from html.parser import HTMLParser
from pathlib import Path

from . import safety

# ---------------------------------------------------------------- model adapter

def llm_callable(llm):
    """Accept a callable call_json(purpose, prompt, schema_hint="") or an object/module with .call_json
    (geolab.pipeline passes the module geolab.llm)."""
    if llm is None:
        return None
    import types
    if isinstance(llm, types.ModuleType) or not callable(llm):
        fn = getattr(llm, "call_json", None)
        if fn is None:
            raise TypeError("llm must be callable or provide call_json")
        return fn
    return llm


# ---------------------------------------------------------------- HTML parsing

_SKIP = {"script", "style", "noscript", "template", "svg", "head", "iframe", "object"}
_BLOCK = {"p", "div", "li", "br", "h1", "h2", "h3", "h4", "h5", "h6", "tr", "section", "article",
          "header", "footer", "nav", "ul", "ol", "table", "main", "aside", "form", "dd", "dt", "blockquote"}
_VOID = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "param", "source", "track", "wbr"}
_CLOSES_P = _BLOCK - {"br", "li", "dd", "dt", "tr"}
# hidden nodes (SEC, S-B3): text a person does not see must not reach a model
_HIDDEN_STYLE = re.compile(
    r"display\s*:\s*none|visibility\s*:\s*(hidden|collapse)|font-size\s*:\s*0(\.0+)?(px|em|rem|%|pt)?\s*(;|!|$)|"
    r"opacity\s*:\s*0(\.0+)?\s*(;|!|$)|(left|top|right|text-indent|margin-left|margin-top)\s*:\s*-\d{3,}|"
    r"clip\s*:\s*rect\(\s*0|clip-path\s*:\s*inset\(\s*(50|100)%|transform\s*:\s*scale\(\s*0\s*\)", re.I)
_ZERO_BOX = re.compile(r"(^|;)\s*(width|height|max-width|max-height)\s*:\s*0(px)?\s*(;|!|$)", re.I)


def _is_hidden(tag: str, a: dict) -> bool:
    if tag == "template" or "hidden" in a or a.get("aria-hidden", "").strip().lower() == "true":
        return True
    st = a.get("style", "")
    if not st:
        return False
    if _HIDDEN_STYLE.search(st):
        return True
    return bool(_ZERO_BOX.search(st)) and ("overflow" in st.lower() or len(_ZERO_BOX.findall(st)) >= 2)


class _PageParser(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.lang = ""
        self.title = ""
        self.meta: dict[str, str] = {}
        self.links: list[dict] = []
        self.jsonld_raw: list[str] = []
        self.h1: list[str] = []
        self.h2: list[str] = []
        self.canonical = ""
        self.itemtypes: list[str] = []
        self._stack: list[str] = []
        self._skip_depth = 0
        self._text: list[str] = []
        self._noscript: list[str] = []
        self._script_chars = 0
        self._in_title = False
        self._in_jsonld = False
        self._jsonld_buf: list[str] = []
        self._in_noscript = 0
        self._heading: str | None = None
        self._heading_buf: list[str] = []
        self._link: dict | None = None
        self.script_count = 0
        self.root_shell = False
        self._open: list[tuple[str, bool]] = []   # open elements and whether each hides its content
        self._hidden = 0
        self.hidden_chars = 0

    def _pop_to(self, tag: str) -> None:
        if not any(t == tag for t, _h in self._open):
            return
        while self._open:
            t, h = self._open.pop()
            if h:
                self._hidden -= 1
            if t == tag:
                return

    def handle_starttag(self, tag, attrs):
        a = {k.lower(): (v or "") for k, v in attrs}
        if tag not in _VOID:
            if self._open and ((tag in _CLOSES_P and self._open[-1][0] == "p") or
                               (tag == "li" and self._open[-1][0] == "li")):
                self._pop_to(self._open[-1][0])      # implicit close, as browsers do
            hid = _is_hidden(tag, a)
            self._open.append((tag, hid))
            if hid:
                self._hidden += 1
        if tag == "html" and a.get("lang"):
            self.lang = a["lang"].strip()
        if tag == "meta":
            key = (a.get("property") or a.get("name") or a.get("http-equiv") or "").lower()
            if key and "content" in a:
                self.meta.setdefault(key, a["content"].strip())
        if tag == "link" and "canonical" in a.get("rel", "").lower():
            self.canonical = a.get("href", "")
        if a.get("itemtype"):
            self.itemtypes.append(a["itemtype"])
        if tag in ("div", "main") and a.get("id") in ("root", "app", "__next", "__nuxt", "svelte"):
            self.root_shell = True
        if tag == "script":
            self.script_count += 1
            if "ld+json" in a.get("type", "").lower():
                self._in_jsonld = True
                self._jsonld_buf = []
        if tag == "noscript":
            self._in_noscript += 1
        if tag == "title":
            self._in_title = True
        if tag in ("h1", "h2"):
            self._heading = tag
            self._heading_buf = []
        if tag == "a":
            self._link = {"href": a.get("href", ""), "text": [], "title": a.get("title", "") or a.get("aria-label", "")}
        if tag in _SKIP and tag != "head":
            self._skip_depth += 1
        if tag in _BLOCK:
            self._text.append("\n")
        elif not self._skip_depth:
            self._text.append(" ")
            if self._link is not None and tag != "a":
                self._link["text"].append(" ")

    def handle_endtag(self, tag):
        if tag not in _VOID:
            self._pop_to(tag)
        if tag == "script" and self._in_jsonld:
            self.jsonld_raw.append("".join(self._jsonld_buf))
            self._in_jsonld = False
        if tag == "noscript" and self._in_noscript:
            self._in_noscript -= 1
        if tag == "title":
            self._in_title = False
        if tag in ("h1", "h2") and self._heading == tag:
            txt = _ws(" ".join(self._heading_buf))
            if txt:
                (self.h1 if tag == "h1" else self.h2).append(txt)
            self._heading = None
        if tag == "a" and self._link is not None:
            self._link["text"] = _ws(" ".join(self._link["text"]))
            self.links.append(self._link)
            self._link = None
        if tag in _SKIP and tag != "head" and self._skip_depth:
            self._skip_depth -= 1
        if tag in _BLOCK:
            self._text.append("\n")
        elif not self._skip_depth:
            self._text.append(" ")

    def handle_data(self, data):
        if self._in_jsonld:
            self._jsonld_buf.append(data)
            return
        if self._in_title:
            self.title += data
            return
        if self._hidden:
            self.hidden_chars += len(data.strip())
            return
        if self._in_noscript:
            self._noscript.append(data)
        if self._skip_depth:
            if self._stack is not None:
                self._script_chars += len(data)
            return
        self._text.append(data)
        if self._heading:
            self._heading_buf.append(data)
        if self._link is not None:
            self._link["text"].append(data)


def _ws(s: str) -> str:
    return re.sub(r"\s+", " ", s or "").strip()


def parse_html(html: str, base_url: str = "") -> dict:
    p = _PageParser()
    try:
        p.feed(html or "")
        p.close()
    except Exception:
        pass
    lines = [_ws(x) for x in "".join(p._text).split("\n")]
    text = "\n".join(x for x in lines if x)
    jsonld = []
    for raw in p.jsonld_raw:
        try:
            jsonld.append(json.loads(raw.strip()))
        except Exception:
            continue
    links = []
    for l in p.links:
        href = l["href"].strip()
        if not href or href.startswith(("#", "mailto:", "tel:", "javascript:")):
            continue
        links.append({"url": urllib.parse.urljoin(base_url, href).split("#")[0], "text": l["text"] or l["title"]})
    return {"lang": p.lang, "title": _ws(p.title), "meta": p.meta, "links": links, "jsonld": jsonld,
            "jsonld_errors": len(p.jsonld_raw) - len(jsonld), "h1": p.h1, "h2": p.h2, "text": text,
            "noscript_text": _ws(" ".join(p._noscript)), "script_chars": p._script_chars,
            "script_count": p.script_count, "canonical": p.canonical, "itemtypes": p.itemtypes,
            "root_shell": p.root_shell, "html_chars": len(html or ""), "hidden_chars_dropped": p.hidden_chars}


def jsonld_nodes(jsonld: list) -> list[dict]:
    """Flatten JSON-LD blocks (@graph, lists, nested objects) into a list of typed nodes."""
    out: list[dict] = []

    def walk(x, depth=0):
        if depth > 6:
            return
        if isinstance(x, list):
            for i in x:
                walk(i, depth + 1)
        elif isinstance(x, dict):
            if "@type" in x:
                out.append(x)
            for k, v in x.items():
                if k != "@context" and isinstance(v, (dict, list)):
                    walk(v, depth + 1)
    walk(jsonld)
    return out


def node_types(node: dict) -> list[str]:
    t = node.get("@type")
    return [str(x) for x in t] if isinstance(t, list) else ([str(t)] if t else [])


# ---------------------------------------------------------------- people scrubbing

_ROLE_WORDS = (r"founder|co-founder|cofounder|ceo|cto|coo|president|vice[- ]president|chair(?:man|woman|person)?|"
               r"head of|lead|manager|director|board member|treasurer|secretary|obmann|obfrau|präsident(?:in)?|"
               r"gründer(?:in)?|vorstand|vorsitzende[rn]?|geschäftsführer(?:in)?|kassier(?:in)?|leiter(?:in)?|"
               r"inhaber(?:in)?|organi[sz]er|speaker|host|moderator(?:in)?|team lead|mentor(?:in)?|"
               r"kontakt|contact|ansprechperson|ansprechpartner(?:in)?|contact person")
_NAME = r"[A-ZÄÖÜ][a-zäöüßéèáàíóúčšžćđ'\-]+(?:\s+(?:von|van|de|der)\s+)?(?:\s+[A-ZÄÖÜ][a-zäöüßéèáàíóúčšžćđ'\-]+){1,2}"
_FIRST_NAMES = set("""
alex alexander alexandra andreas erika teodora anna anja anton artem artur ben benjamin bernhard christian christina christoph
clara daniel daniela david denis dmitry dima elena elina elisabeth emil emma eva fabian felix florian franz
fedor fedya georg gregor hannah hans helena ines ivan jakob jan johanna johannes jonas julia julian katharina
kevin klara konstantin laura lena leon lisa lukas magdalena marie maria mario markus martin matthias max
maximilian michael michaela mike mikhail misha moritz nadia natalia nikolai nina oliver olga patrick paul peter
philipp raphael sarah sebastian simon sofia sophie sonja stefan stephan tobias thomas valentin valentina
victoria viktor vladimir volodya wolfgang yana yuri
""".split())


def find_people(parsed_pages: list[dict], org_terms=()) -> set[str]:
    """Collect names of individual people: JSON-LD Person nodes, 'Name, role' / 'role: Name' patterns,
    and capitalised bigrams whose first word is a common first name."""
    names: set[str] = set()
    for pg in parsed_pages:
        for n in jsonld_nodes(pg.get("jsonld", [])):
            if "Person" in node_types(n) and isinstance(n.get("name"), str):
                names.add(n["name"].strip())
            for key in ("founder", "author", "employee", "member", "contactPoint"):
                v = n.get(key)
                for x in (v if isinstance(v, list) else [v]):
                    if isinstance(x, dict) and isinstance(x.get("name"), str) and "Person" in node_types(x):
                        names.add(x["name"].strip())
        text = pg.get("text", "")
        # role words case-insensitive, the name itself must be capitalised (no re.I on _NAME)
        for m in re.finditer(rf"({_NAME})\s*[,\-–|(]\s*(?i:{_ROLE_WORDS})\b", text):
            names.add(m.group(1).strip())
        for m in re.finditer(rf"(?i:\b(?:{_ROLE_WORDS}))\s*[:\-–]?\s*({_NAME})", text):
            names.add(m.group(1).strip())
        # credits like "Konzept & Design: Erika Muster," or "Photo: Max Muster"
        for m in re.finditer(r"(?im)^[^\n:]{2,30}:\s*([A-ZÄÖÜ][a-zäöüßé\-]+ [A-ZÄÖÜ][a-zäöüßé\-]+)(?=\s*(?:,|$|\(|\[))", text):
            names.add(m.group(1).strip())
        for m in re.finditer(r"\b([A-ZÄÖÜ][a-zäöüß]+)\s+([A-ZÄÖÜ][a-zäöüß\-]+)\b", text):
            if m.group(1).lower() in _FIRST_NAMES:
                names.add(m.group(0))
    # keep only plausible person names (2-4 tokens, each capitalised), never the brand or a place
    not_names = {t.lower() for t in org_terms if t} | {f.lower() for forms in CITY_FORMS.values() for f in forms}
    not_names |= {"coworking", "club", "verein", "gmbh", "space", "office", "team", "university", "universität",
                  "straße", "strasse", "gasse", "platz", "festsaal", "campus", "events", "workshops"}
    clean = set()
    for n in names:
        toks = n.split()
        if not (2 <= len(toks) <= 4 and all(t[:1].isupper() or t in ("von", "van", "de", "der") for t in toks)):
            continue
        if any(t.lower() in not_names or any(x in t.lower() for x in ("straße", "strasse", "gasse")) for t in toks):
            continue
        clean.add(n)
    return clean


def scrub_people(text: str, people: set[str]) -> str:
    if not text:
        return text
    out = text
    for n in sorted(people, key=len, reverse=True):
        out = re.sub(re.escape(n), "[person]", out)
    return out


_PHONE = re.compile(r"(?<!\w)(?:\+|00)?\d[\d /()\-]{6,}\d(?!\w)")


def org_mailbox(local: str, org_terms=()) -> bool:
    l = local.lower()
    return bool(_GENERIC_MAILBOX.match(local)) or any(t and len(t) >= 3 and t.lower() in l for t in org_terms)


def redact(text: str, people: set[str], org_terms=()) -> str:
    """Page text as it may leave this machine (model prompt) or be stored: people's names, personal
    mailboxes and phone numbers replaced. Generic and organisation mailboxes (office@, <brand>@ ...) stay."""
    out = scrub_people(text or "", people)
    out = _EMAIL.sub(lambda m: m.group(0) if org_mailbox(m.group(1), org_terms) else "[email]", out)
    out = _PHONE.sub(lambda m: m.group(0) if re.fullmatch(r"[\d.\-/ ]*(19|20)\d\d[\d.\-/ ]*", m.group(0)) and len(re.sub(r"\D", "", m.group(0))) <= 8 else "[phone]", out)
    return out


def mentions_person(text: str, people: set[str]) -> bool:
    return any(n in (text or "") for n in people)


_GENERIC_MAILBOX = re.compile(r"^(info|office|hello|hallo|hi|contact|kontakt|team|mail|events?|booking|bookings|"
                              r"support|servus|admin|club|post|service|sales|reception|empfang|buchung|anfrage|"
                              r"membership|members|partners?|press|presse|jobs|community|board|vorstand)$", re.I)

# ---------------------------------------------------------------- rules: categories, places

CITY_FORMS = {
    "Vienna": ["Vienna", "Wien"], "Graz": ["Graz"], "Linz": ["Linz"], "Salzburg": ["Salzburg"],
    "Innsbruck": ["Innsbruck"], "Klagenfurt": ["Klagenfurt"], "Berlin": ["Berlin"], "Munich": ["Munich", "München"],
    "Hamburg": ["Hamburg"], "Cologne": ["Cologne", "Köln"], "Zurich": ["Zurich", "Zürich"], "Prague": ["Prague", "Prag"],
    "Budapest": ["Budapest"], "Bratislava": ["Bratislava", "Pressburg"],
}
CITY_COUNTRY = {"Vienna": "AT", "Graz": "AT", "Linz": "AT", "Salzburg": "AT", "Innsbruck": "AT", "Klagenfurt": "AT",
                "Berlin": "DE", "Munich": "DE", "Hamburg": "DE", "Cologne": "DE", "Zurich": "CH", "Prague": "CZ",
                "Budapest": "HU", "Bratislava": "SK"}
TLD_COUNTRY = {"at": "AT", "de": "DE", "ch": "CH", "cz": "CZ", "hu": "HU", "sk": "SK"}
COUNTRY_LANGS = {"AT": ["de", "en"], "DE": ["de", "en"], "CH": ["de", "en"], "CZ": ["cs", "en"],
                 "HU": ["hu", "en"], "SK": ["sk", "en"]}

# category key -> (label, keywords). Order matters: first category with enough hits wins.
CATEGORIES = [
    ("coworking", "coworking space", ["coworking", "co-working", "day pass", "tagespass", "tageskarte", "hot desk",
                                       "flex desk", "fixdesk", "fix desk", "schreibtisch", "arbeitsplatz mieten", "desk"]),
    ("student_club", "student club", ["student club", "student association", "studierende", "studenten", "student society",
                                       "studentenverein", "student-run", "students", "universit", "hochschul", "verein",
                                       "club", "society", "association"]),
    ("course", "course provider", ["course", "kurs", "workshop", "training", "bootcamp", "lehrgang", "seminar"]),
    ("restaurant", "restaurant or café", ["restaurant", "café", "cafe", "speisekarte", "menu", "brunch", "lunch"]),
    ("event_venue", "event venue", ["event location", "eventlocation", "venue", "veranstaltungsraum", "seminarraum"]),
]
SCHEMA_CATEGORY = {"CoworkingSpace": "coworking", "LocalBusiness": None, "Restaurant": "restaurant",
                   "CafeOrCoffeeShop": "restaurant", "EducationalOrganization": "student_club",
                   "CollegeOrUniversity": None, "Course": "course", "NGO": "student_club"}
TOPICS = [("AI", ["artificial intelligence", "künstliche intelligenz", " ai ", " ki ", "machine learning", "genai", "llm"]),
          ("data science", ["data science", "datenwissenschaft"]), ("entrepreneurship", ["startup", "entrepreneur", "gründ"]),
          ("design", ["design"]), ("software development", ["coding", "programming", "programmier", "software"])]
AUDIENCES = [("students", ["student", "studierende", "studenten", "uni "]), ("freelancers", ["freelancer", "freiberuf", "selbstständig"]),
             ("startups", ["startup", "start-up", "gründer"]), ("remote workers", ["remote", "digital nomad", "homeoffice", "home office"]),
             ("companies and teams", ["teams", "unternehmen", "companies", "firmen", "corporate"]),
             ("researchers", ["research", "forschung", "researchers"]), ("travellers", ["tourist", "travel", "reisende", "visitors"])]

_DE_WORDS = set(("und der die das ist nicht mit für auf wir ein eine einen einem sie zu den von im dem bei auch oder uns "
                  "unser ich wo was wie gibt es bin man mir am kann welche welcher für um zum zur sich noch diesen nächste "
                  "brauche suche habe sind wird werden mich dich du ihr kostet kosten gut gute besten").split())
_EN_WORDS = set(("and the is are not with for on we a an you to of our at or your us this that i can which where what how "
                 "my any there me it be have need get looking want do does best good cost costs").split())


def detect_language(text: str) -> str:
    """'de', 'en' or '' when the stopword counts do not decide."""
    words = re.findall(r"[a-zäöüß]+", (text or "").lower())[:3000]
    de = sum(1 for w in words if w in _DE_WORDS) + 2 * sum(1 for w in words if re.search(r"[äöüß]", w))
    en = sum(1 for w in words if w in _EN_WORDS)
    if de == en:
        return ""
    return "de" if de > en else "en"


def _count(text_l: str, kws) -> int:
    return sum(text_l.count(k) for k in kws)


# ---------------------------------------------------------------- page selection

LINK_CATEGORIES = [
    ("offer", ["day pass", "tagespass", "tageskarte", "preise", "pricing", "prices", "tarife", "price", "membership",
               "mitgliedschaft", "mitglied werden", "join", "become a member", "angebot", "offer", "services", "leistungen",
               "coworking", "tickets", "book", "buchen"]),
    ("events", ["events", "event", "veranstaltungen", "termine", "calendar", "kalender", "workshops", "meetups"]),
    ("about", ["about", "über uns", "ueber uns", "about us", "who we are", "mission", "verein", "wir", "team"]),
    ("contact", ["kontakt", "contact", "anfahrt", "standort", "location", "impressum"]),
]


def choose_pages(main_url: str, links: list[dict], k: int = 3) -> list[str]:
    from .net import same_site
    chosen: list[str] = []
    main_norm = main_url.rstrip("/")
    seen = {main_norm}
    for _cat, kws in LINK_CATEGORIES:
        best = None
        for l in links:
            u = l["url"]
            if not u.startswith("http") or not same_site(u, main_url):
                continue
            if re.search(r"\.(pdf|jpg|jpeg|png|gif|zip|webp|svg|mp4|ics)(\?|$)", u, re.I):
                continue
            norm = u.rstrip("/")
            if norm in seen:
                continue
            txt = (l["text"] or "").lower()
            path = urllib.parse.urlsplit(u).path.lower()
            score = 0
            for i, kw in enumerate(kws):
                if kw in txt:
                    score = max(score, 100 - i)
                elif kw.replace(" ", "-") in path or kw.replace(" ", "") in path:
                    score = max(score, 60 - i)
            if score and (best is None or score > best[0]):
                best = (score, u)
        if best:
            chosen.append(best[1])
            seen.add(best[1].rstrip("/"))
        if len(chosen) >= k:
            break
    return chosen


# ---------------------------------------------------------------- claims by rules

_PRICE = re.compile(r"(?:€\s?\d{1,4}(?:[.,]\d{2})?|\d{1,4}(?:[.,]\d{2})?\s?(?:€|EUR|Euro)\b|\bEUR\s?\d{1,4}(?:[.,]\d{2})?)", re.I)
_DATE = re.compile(r"\b(\d{1,2}\.\s?\d{1,2}\.\s?(?:20\d{2})|\d{1,2}\.?\s(?:Jan|Feb|Mär|Mar|Apr|Mai|May|Jun|Jul|Aug|Sep|Okt|Oct|Nov|Dez|Dec)[a-zä]*\.?\s20\d{2}|"
                   r"(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\.?\s\d{1,2},?\s20\d{2}|20\d{2}-\d{2}-\d{2})\b")
_DATE_NOYEAR = re.compile(r"\b(\d{1,2}\.?\s(?:JAN|FEB|MAR|MÄR|APR|MAY|MAI|JUN|JUL|AUG|SEP|OCT|OKT|NOV|DEC|DEZ)[A-Za-zä]*)\b(?!\.?\s20\d{2})", re.I)
_FREE = re.compile(r"\b(free|kostenlos|gratis|free of charge)\b", re.I)
_POSTCODE = re.compile(r"\b(?:[A-ZÄÖÜ][a-zäöüß\-]+(?:straße|strasse|gasse|platz|weg|ring|allee|zeile|markt|lände|kai)\s?\d+[a-z]?(?:[/\-]\d+)*,?\s*)?\b(1\d{3})\s(?:Wien|Vienna)\b")
_EMAIL = re.compile(r"\b([A-Za-z0-9._%+\-]+)@([A-Za-z0-9.\-]+\.[a-z]{2,})\b")
_NUMBER = re.compile(r"\b(\d{2,6}\+?)\s(members|mitglieder|students|studierende|events|veranstaltungen|desks|arbeitsplätze|"
                     r"m²|qm|square meters|participants|teilnehmer(?:innen)?|partners|partner)\b", re.I)


def _sentence_around(text: str, start: int, end: int, width: int = 160) -> str:
    a = max(text.rfind("\n", 0, start), text.rfind(". ", 0, start))
    a = a + 1 if a >= 0 and start - a < width else max(0, start - width // 2)
    b_candidates = [x for x in (text.find("\n", end), text.find(". ", end)) if x != -1]
    b = min(b_candidates) if b_candidates else len(text)
    if b - end > width:
        b = end + width // 2
    return _ws(text[a:b + 1])


def rule_claims(pages: list[dict], people: set[str], max_per_kind: int = 6, org_terms=()) -> list[dict]:
    claims: list[dict] = []
    seen = set()

    def add(kind, text, value, url):
        key = (kind, value.lower())
        if key in seen or mentions_person(text, people):
            return
        if sum(1 for c in claims if c["kind"] == kind) >= max_per_kind:
            return
        seen.add(key)
        claims.append({"id": f"c{len(claims) + 1}", "kind": kind, "text": text[:240], "value": value, "source_url": url})

    for pg in pages:
        text, url = pg.get("text", ""), pg.get("url", "")
        for m in _PRICE.finditer(text):
            add("price", _sentence_around(text, m.start(), m.end()), _ws(m.group(0)), url)
        for m in _DATE.finditer(text):
            sent = _sentence_around(text, m.start(), m.end())
            kind = "event" if re.search(r"event|workshop|meetup|hackathon|veranstaltung|talk|vortrag|termin", sent, re.I) else "date"
            add(kind, sent, m.group(1), url)
        for m in _DATE_NOYEAR.finditer(text):
            sent = _sentence_around(text, m.start(), m.end())
            if _DATE.search(sent):
                continue
            kind = "event" if re.search(r"event|workshop|meetup|hackathon|veranstaltung|talk|vortrag|termin|seats|plätze|start", sent, re.I) else "date"
            add(kind, sent + " (no year on page)", _ws(m.group(1)), url)
        for m in re.finditer(r"(?i)(?<![a-z])(free|kostenlos|gratis)(?![a-z])|(?<=[A-Z]{3})(Free)(?![a-z])", text):
            a, b = text.rfind("\n", 0, m.start()) + 1, text.find("\n", m.end())
            sent = _ws(text[a:b if b != -1 else len(text)])[:240]
            if re.search(r"event|workshop|seat|entry|eintritt|member|mitglied|talk|account|join|kurs|course", sent, re.I):
                add("price", sent, (m.group(1) or m.group(2)).lower(), url)
        for m in _POSTCODE.finditer(text):
            add("location", _sentence_around(text, m.start(), m.end()), _ws(m.group(0)), url)
        for m in _EMAIL.finditer(text):
            if org_mailbox(m.group(1), org_terms):
                add("contact", m.group(0), m.group(0), url)
        for m in _NUMBER.finditer(text):
            add("number", _sentence_around(text, m.start(), m.end()), _ws(m.group(0)), url)
    return claims


# ---------------------------------------------------------------- main entry

def _first_sentence(s: str, limit: int = 220) -> str:
    s = _ws(s)
    m = re.search(r"^(.{20,}?[.!?])(\s|$)", s)
    out = m.group(1) if m else s
    return out[:limit]


def _domain(url: str) -> str:
    h = urllib.parse.urlsplit(url).netloc.lower()
    return h[4:] if h.startswith("www.") else h


def _name_candidates(title: str, meta: dict, nodes: list[dict], domain: str) -> list[tuple[str, str]]:
    """(source, candidate) in order of preference: og:site_name, JSON-LD organisation name, title part, domain."""
    out = []
    if meta.get("og:site_name"):
        out.append(("og:site_name", meta["og:site_name"]))
    for n in nodes:
        if set(node_types(n)) & {"Organization", "LocalBusiness", "NGO", "EducationalOrganization", "CoworkingSpace",
                                 "Corporation", "WebSite"} and isinstance(n.get("name"), str):
            out.append(("json-ld", n["name"]))
    stem = domain.split(".")[0]
    parts = [p.strip() for p in re.split(r"\s[|\-–—·:]\s", title or "") if p.strip()]
    best = next((p for p in parts if stem.lower() in p.lower().replace(" ", "")), None)
    if best is None and parts:
        best = min(parts, key=len) if len(parts) > 1 else parts[0]
    if best:
        out.append(("title", best))
    out.append(("domain", stem))
    return out


def name_with_check(title: str, meta: dict, nodes: list[dict], domain: str) -> tuple[str, dict]:
    """(name, name_check). Every candidate goes through safety.check_name (at most 60 characters, a phrase, no
    instruction); the first that passes wins. name_check records the winner's source and action and every
    candidate that was cut or rejected before it."""
    tried = []
    for source, cand in _name_candidates(title, meta, nodes, domain):
        name, rec = safety.check_name(cand, source)
        if rec["action"] != "ok":
            tried.append(rec)
        if name:
            return name, {"source": source, "action": rec["action"], "reason": rec["reason"], "candidates": tried}
    stem = domain.split(".")[0][:safety.MAX_NAME_CHARS] or "offer"
    return stem, {"source": "domain", "action": "fallback", "reason": "no candidate passed", "candidates": tried}


def _name_from(title: str, meta: dict, nodes: list[dict], domain: str) -> str:
    return name_with_check(title, meta, nodes, domain)[0]


_SMALL = {"of", "for", "and", "the", "in", "at", "für", "und", "der", "die", "das", "an", "zur", "zum", "&", "-", "–"}


def long_forms(text: str, acronym: str) -> list[str]:
    """Long forms of an acronym stated in the text: 'Long Name (ACR)', 'ACR (Long Name)', or a run of capitalised
    words whose initials spell the acronym ('Neural AI Club' -> NAIC; all-caps words count with all their letters).
    Only what the page says; nothing is guessed."""
    acr = re.sub(r"[^A-Za-z]", "", acronym or "").upper()
    if len(acr) < 2 or not text:
        return []
    found = []

    def initials(words):
        if not words or words[0].lower() in _SMALL or any(w.upper() == acr for w in words):
            return ""
        out = ""
        for w in words:
            if w.lower() in _SMALL:
                continue
            out += w if (w.isupper() and len(w) <= 4) else w[0].upper()
        return out.upper()
    for m in re.finditer(rf"([A-ZÄÖÜ][\w'’\-]+(?:\s+[\w'’&\-]+){{1,7}})\s*\(\s*{re.escape(acronym)}\s*\)", text):
        words = m.group(1).split()
        for i in range(len(words)):  # shortest suffix whose initials spell the acronym
            if initials(words[i:]) == acr:
                found.append(" ".join(words[i:]))
                break
    for m in re.finditer(rf"\b{re.escape(acronym)}\s*\(\s*([A-ZÄÖÜ][^()]{{3,80}}?)\s*\)", text):
        if initials(m.group(1).split()) == acr:
            found.append(m.group(1).strip())
    toks = re.findall(r"[A-Za-zÄÖÜäöüß'’\-&]+", text)
    for i in range(len(toks)):
        if not toks[i][:1].isupper() or toks[i].upper() == acr:
            continue
        for j in range(i + 2, min(i + 9, len(toks)) + 1):
            words = toks[i:j]
            if not all(w[:1].isupper() or w.lower() in _SMALL for w in words) or words[-1].lower() in _SMALL:
                break
            if initials(words) == acr:
                found.append(" ".join(words))
                break
    return list(dict.fromkeys(found))


def _aliases(name: str, domain: str, nodes: list[dict], meta: dict, people: set[str], texts=()) -> list[str]:
    stem = domain.split(".")[0]
    cands = [name, stem, domain, stem.upper(), meta.get("og:site_name", "")]
    for n in nodes:
        alt = n.get("alternateName")
        for a in (alt if isinstance(alt, list) else [alt]):
            if isinstance(a, str):
                cands.append(a)
    m = re.match(r"^([A-Za-z0-9]{2,10})\s*[\-–(]\s*(.+?)\)?$", name or "")
    if m:
        cands += [m.group(1), m.group(2)]
    for acr in {name, stem.upper()}:
        if acr and re.fullmatch(r"[A-Z0-9]{2,8}", acr.upper()) and len(acr) <= 8:
            for t in texts:
                cands += long_forms(t, acr if acr.isupper() else acr.upper())
    out, seen = [], set()
    for c in cands:
        c = _ws(c or "")
        if not c or len(c) < 2 or c.lower() in seen or mentions_person(c, people):
            continue
        seen.add(c.lower())
        out.append(c)
    return out


def rules_extract(url: str, final_url: str, pages: list[dict], parsed_main: dict) -> dict:
    domain = _domain(final_url or url)
    nodes = jsonld_nodes([p for pg in pages for p in pg.get("jsonld", [])])
    stem0 = domain.split(".")[0]
    people = find_people(pages, org_terms=[stem0] + re.findall(r"[A-Za-zÄÖÜäöüß]{3,}", parsed_main.get("meta", {}).get("og:site_name", "")))
    meta = parsed_main.get("meta", {})
    all_text = "\n".join(pg.get("text", "") for pg in pages)
    tl = " " + all_text.lower() + " " + (parsed_main.get("title", "") + " " + meta.get("description", "")).lower() + " "
    name, name_check = name_with_check(parsed_main.get("title", ""), meta, nodes, domain)
    name = scrub_people(name, people)

    # category: JSON-LD first, then keyword counts
    category_key = None
    for n in nodes:
        for t in node_types(n):
            if SCHEMA_CATEGORY.get(t):
                category_key = SCHEMA_CATEGORY[t]
                break
        if category_key:
            break
    if not category_key:
        head = " " + " ".join([parsed_main.get("title", ""), meta.get("description", ""), meta.get("og:description", ""),
                               " ".join(parsed_main.get("h1", [])), all_text[:300]]).lower() + " "
        scores = [(k, _count(tl, kws) + 3 * _count(head, kws)) for k, _lbl, kws in CATEGORIES]
        scores = [s for s in scores if s[1] >= 2]
        # what the organisation IS (said in title/description/h1) beats what it DOES (workshops, events)
        if re.search(r"\b(club|verein|society|association|studierendenverein|student organi[sz]ation)\b", head) \
                and not re.search(r"cowork", head):
            category_key = "student_club"
        elif scores:
            category_key = max(scores, key=lambda s: s[1])[0]
    topic = ""
    for t, kws in TOPICS:
        if _count(tl, kws) >= 2 or (t == "AI" and re.search(r"\bAI\b|\bKI\b", name)):
            topic = t
            break
    label = dict((k, l) for k, l, _ in CATEGORIES).get(category_key, "local service")
    if category_key == "student_club" and topic:
        label = f"student {topic} club"

    # market
    city = ""
    for n in nodes:
        addr = n.get("address")
        for a in (addr if isinstance(addr, list) else [addr]):
            if isinstance(a, dict) and a.get("addressLocality"):
                loc = a["addressLocality"]
                for c, forms in CITY_FORMS.items():
                    if any(f.lower() in str(loc).lower() for f in forms):
                        city = c
    if not city:
        counts = {c: sum(tl.count(f.lower()) for f in forms) for c, forms in CITY_FORMS.items()}
        best = max(counts.items(), key=lambda x: x[1])
        if best[1] > 0:
            city = best[0]
    tld = domain.rsplit(".", 1)[-1]
    country = CITY_COUNTRY.get(city) or TLD_COUNTRY.get(tld, "")
    if not city and country == "AT":
        city = ""  # do not guess a city from the TLD alone
    site_lang = (parsed_main.get("lang", "") or "").split("-")[0].lower() or detect_language(all_text)
    langs = [l for l in [site_lang] + COUNTRY_LANGS.get(country, ["en"]) if l]
    languages = list(dict.fromkeys(langs))
    audience = ", ".join(a for a, kws in AUDIENCES if _count(tl, kws) >= 2) or ""
    segment = "students" if "students" in audience else ("B2B" if "companies" in audience else "B2C")
    long_lines = [l for l in (parsed_main.get("text", "") or all_text).split("\n") if len(l) >= 60]
    positioning = scrub_people(_first_sentence(meta.get("description") or meta.get("og:description")
                                               or (long_lines[0] if long_lines else all_text[:300])), people)
    org_terms = [domain.split(".")[0], name]
    claims = rule_claims(pages, people, org_terms=org_terms)
    aliases, alias_notes = safety.clean_names(_aliases(name, domain, nodes, meta, people,
                                                       texts=[all_text, parsed_main.get("title", ""),
                                                              meta.get("description", "")]), "alias")
    if alias_notes:
        name_check["aliases_dropped_or_cut"] = len(alias_notes)
    return {"_org_terms": org_terms, "name": name, "name_check": name_check, "aliases": aliases or [name],
            "category": label,
            "category_key": category_key or "generic", "topic": topic,
            "market": {"city": city, "country": country, "segment": segment},
            "market_label": f"{label} in {city}" if city else label,
            "languages": languages, "audience": audience, "positioning": positioning, "claims": claims,
            "_people": people}


LLM_SCHEMA = ('{"name":"", "aliases":[""], "category":"short English label, e.g. coworking space", '
              '"category_key":"coworking|meeting_room|student_club|course|restaurant|event_venue|generic", "topic":"one or two words, e.g. AI", '
              '"market":{"city":"English city name","country":"ISO-2","segment":""}, "languages":["de","en"], '
              '"audience":"", "positioning":"one sentence", '
              '"claims":[{"kind":"price|date|event|feature|location|contact|number|other","text":"short quote from the page",'
              '"value":"exact value as written on the page","source_url":""}]}')


def _llm_prompt(url: str, pages: list[dict], budget_chars: int = 14000) -> str:
    per = max(1500, budget_chars // max(1, len(pages)))
    blocks = [{"url": pg.get("url", ""), "title": pg.get("title", ""), "text": (pg.get("text") or "")[:per]}
              for pg in pages]
    return ("You read the public web pages of one offer (a service, product, club or event series) and describe it "
            "for a market analysis. Use only what the pages say. Rules:\n"
            "- name: the offer's own brand name; aliases: other spellings, abbreviation, the domain without TLD.\n"
            "- market: where buyers are (city in English, ISO country code), segment (who buys: e.g. students, freelancers, B2B).\n"
            "- languages: languages buyers in this market use to ask (for Vienna: de and en), site language first.\n"
            "- positioning: one neutral sentence on what is offered to whom, no marketing adjectives.\n"
            "- claims: up to 12 checkable facts (prices, dates of upcoming events, address, opening hours, features, numbers),"
            " each with value copied exactly as on the page and the page URL it came from.\n"
            "- Never include names of individual people anywhere (no founders, team members, speakers).\n"
            "- Copy quoted values from the decoded page text, not from its JSON escapes.\n"
            + safety.DATA_RULE + "\n"
            "The offer URL is in field offer_url, the pages (url, title, text) in field pages.\n\n"
            + safety.data_block("offer_url", url) + "\n\n" + safety.data_block("pages", blocks))


def _norm(s: str) -> str:
    return re.sub(r"\s+", " ", (s or "").lower()).strip()


def merge_llm(rules: dict, data: dict, pages: list[dict]) -> dict:
    """Take model fields, keep rules where the model is empty, verify every claim against page text."""
    people = rules.get("_people", set())
    out = dict(rules)
    for key in ("name", "category", "category_key", "topic", "audience", "positioning"):
        v = data.get(key)
        if key == "name" and isinstance(v, str) and v.strip():
            n, rec = safety.check_name(v, "model")
            nc = dict(out.get("name_check") or {})
            if n:
                v = n
                if rec["action"] != "ok":
                    nc["candidates"] = list(nc.get("candidates") or []) + [rec]
                nc.update(source="model", action=rec["action"], reason=rec["reason"])
            else:
                nc["candidates"] = list(nc.get("candidates") or []) + [rec]
                v = None   # rejected model name: the rules name stays
            out["name_check"] = nc
        if isinstance(v, str) and v.strip():
            out[key] = scrub_people(v.strip(), people)
    m = data.get("market")
    if isinstance(m, dict):
        out["market"] = {"city": m.get("city") or rules["market"]["city"],
                         "country": (m.get("country") or rules["market"]["country"] or "").upper(),
                         "segment": m.get("segment") or rules["market"]["segment"]}
    if isinstance(data.get("languages"), list) and data["languages"]:
        out["languages"] = list(dict.fromkeys([str(l).lower()[:2] for l in data["languages"] if l]))
    if len(out.get("topic") or "") > 30:
        out["topic"] = rules.get("topic") or ""
    al = safety.clean_names([a for a in (data.get("aliases") or []) if isinstance(a, str)], "model alias")[0]
    stem = (rules["aliases"][1] if len(rules["aliases"]) > 1 else out["name"]).split(".")[0].lower()

    def alias_ok(a):
        # short aliases that are not the brand stem (e.g. a logo fragment "SAI" for "SAII") cause false matches
        return a and not mentions_person(a, people) and (len(a) >= 4 or a.lower() in (stem, out["name"].lower()))
    out["aliases"] = list(dict.fromkeys([out["name"]] + [a for a in al + rules["aliases"] if alias_ok(a)]))
    page_text = {pg["url"]: _norm(pg.get("text", "")) for pg in pages}
    all_text = " ".join(page_text.values())
    claims, dropped = [], 0
    for c in data.get("claims") or []:
        if not isinstance(c, dict):
            continue
        val = _norm(str(c.get("value", "")))
        txt = str(c.get("text", ""))
        if not val or mentions_person(txt + " " + val, people) or find_people([{"text": txt}]):
            dropped += 1
            continue
        src = c.get("source_url") if c.get("source_url") in page_text else None
        hay = page_text.get(src, all_text) if src else all_text
        if val not in hay:
            dropped += 1
            continue
        if not src:
            src = next((u for u, t in page_text.items() if val in t), pages[0]["url"])
        kind = c.get("kind") if c.get("kind") in ("price", "date", "event", "feature", "location", "contact", "number", "other") else "other"
        claims.append({"id": f"c{len(claims) + 1}", "kind": kind, "text": txt[:240], "value": str(c.get("value")), "source_url": src})
    out["claims"] = claims or rules["claims"]
    out["claims_dropped_unverified"] = dropped
    city = out["market"]["city"]
    out["market_label"] = f"{out['category']} in {city}" if city else out["category"]
    return out


def apply_declared(offer: dict, declared: dict | None) -> dict:
    """Client-declared aliases and look-alikes (never guessed by us).
    declared = {"aliases": [...], "lookalikes": [...], "aliases_source": "...", "lookalikes_source": "..."}.
    Declared aliases are appended to `aliases` (dedup, case-insensitive) and listed in `aliases_declared`;
    look-alikes (other organisations the engines may confuse with the offer) go to `lookalikes` and are removed
    from `aliases` if a rule or the model had put them there. Without `declared` the offer is returned unchanged."""
    if not declared or not isinstance(declared, dict):
        return offer
    out = dict(offer)
    al = [a for a in (declared.get("aliases") or []) if isinstance(a, str) and a.strip()]
    lk = [a for a in (declared.get("lookalikes") or []) if isinstance(a, str) and a.strip()]
    low_lk = {x.strip().lower() for x in lk}
    have = [a for a in (out.get("aliases") or []) if a.strip().lower() not in low_lk]
    seen = {a.lower() for a in have}
    for a in al:
        if a.strip().lower() not in seen and a.strip().lower() not in low_lk:
            have.append(a.strip())
            seen.add(a.strip().lower())
    out["aliases"] = have
    if al:
        out["aliases_declared"] = [a.strip() for a in al]
        out["aliases_source"] = str(declared.get("aliases_source") or "declared by the client")
    if lk:
        out["lookalikes"] = list(dict.fromkeys(x.strip() for x in lk))
        out["lookalikes_source"] = str(declared.get("lookalikes_source") or "declared by the client")
    return out


def recognise_with_pages(url: str, llm=None, fetch=None, max_extra: int = 3, declared: dict | None = None) -> tuple[dict, list[str]]:
    if fetch is None:
        from .net import fetch as fetch  # noqa: F811
    llm = llm_callable(llm)
    main = fetch(url)
    final_url = main.get("final_url") or url
    parsed_main = parse_html(main.get("text", ""), final_url)
    pages = [{"url": final_url, "status": main.get("status", 0), "error": main.get("error"), **parsed_main}]
    if main.get("status") == 200:
        for u in choose_pages(final_url, parsed_main["links"], k=max_extra):
            r = fetch(u)
            if r.get("status") == 200 and r.get("text"):
                pp = parse_html(r["text"], r.get("final_url") or u)
                pages.append({"url": r.get("final_url") or u, "status": 200, "error": None, **pp})
            else:
                pages.append({"url": u, "status": r.get("status", 0), "error": r.get("error"), "text": "", "jsonld": [], "title": ""})
    good = [p for p in pages if p.get("status") == 200]
    info = rules_extract(url, final_url, good or pages, parsed_main)
    people = info.get("_people", set())
    recognised_by = "rules"
    if llm is not None and good:
        try:
            ot = info.get("_org_terms", ())
            safe = [{**p, "text": redact(p.get("text", ""), people, ot), "title": redact(p.get("title", ""), people, ot)} for p in good]
            data = llm("recognise", _llm_prompt(final_url, safe), LLM_SCHEMA)
            if isinstance(data, dict):
                info = merge_llm(info, data, good)
                recognised_by = "llm"
        except Exception as e:  # model failure falls back to rules
            info["llm_error"] = f"{type(e).__name__}: {e}"[:200]
    org_terms = info.pop("_org_terms", ())
    info.pop("_people", None)
    offer = {"url": url, "requested_url": url, "final_url": final_url, "domain": _domain(final_url),
             "fetched_at": _dt.datetime.now(_dt.timezone.utc).isoformat(timespec="seconds"),
             **info,
             "pages": [{"url": p["url"], "status": p.get("status", 0), "chars": len(p.get("text", "")),
                        "text_path": f"pages/{i}.txt", **({"error": p["error"]} if p.get("error") else {})}
                       for i, p in enumerate(pages)],
             "recognised_by": recognised_by}
    offer = apply_declared(offer, declared)
    return offer, [redact(p.get("text", ""), people, org_terms) for p in pages]


def recognise_offer(url: str, llm=None, fetch=None, out_dir=None, focus: str | None = None,
                    declared: dict | None = None) -> dict:
    """DESIGN signature. If out_dir is given, page texts are written to out_dir/pages/<i>.txt.
    focus: optional caller-given name of the specific offer on a page that lists several (e.g. "Hot Desk / Daily Desk");
    jobs and prompts are then about that offer.
    declared: optional client-declared {"aliases": [...], "lookalikes": [...]} (see apply_declared); never guessed."""
    offer, texts = recognise_with_pages(url, llm=llm, fetch=fetch, declared=declared)
    if focus:
        offer["focus"] = focus
    try:  # stage 1 (Fedor): page phrases and criteria by rules, no extra model call (add_page_phrases(llm=...) for model)
        offer = add_page_phrases(offer, texts, llm=None, requested_url=url)
    except Exception as e:  # never break recognition
        offer["page_phrases_error"] = f"{type(e).__name__}: {e}"[:200]
    if out_dir is not None:
        d = Path(out_dir) / "pages"
        d.mkdir(parents=True, exist_ok=True)
        for i, t in enumerate(texts):
            (d / f"{i}.txt").write_text(t, encoding="utf-8")
    return offer


# ---------------------------------------------------------------- stage 1 (Fedor): page phrases and criteria (D3a)
# offer.json gains requested_url, final_url, page_phrases [{id, text, url, criterion}] and
# criteria [{id, name, value, phrase_id}] (DESIGN 12.3). Every page phrase must occur in the saved page text;
# check_page_phrases() verifies that in code (whitespace-normalised, case-insensitive).

CRITERIA_NAMES = ("price", "capacity", "booking_unit", "location", "equipment", "availability", "category", "other")


def norm_phrase(s: str) -> str:
    s = (s or "").replace(" ", " ").replace("–", "-").replace("—", "-").replace("‑", "-")
    return re.sub(r"\s+", " ", s).strip().casefold()


def phrase_in_text(phrase: str, text: str) -> bool:
    p = norm_phrase(phrase)
    return bool(p) and p in norm_phrase(text)


_CAPACITY = re.compile(r"(?:(?:bis zu|max\.?|maximal|für|up to|for|seats?|plätze|personen:?)\s*)?\b(\d{1,3})\s*(?:-|bis|to)?\s*(\d{1,3})?\s*"
                       r"(personen|person|pers\.|people|persons|teilnehmer(?:innen)?|participants|seats|sitzplätze|plätze)\b", re.I)
_HOURLY = re.compile(r"(pro stunde|je stunde|/\s?h\b|/\s?std\.?|per hour|an hour|stündlich|stundenweise|hourly|"
                     r"€\s?\d+[.,]?\d*\s?/\s?stunde|stundensatz|stundenpreis|halbtag|ganztag|half day|full day)", re.I)


def _sentence(text: str, start: int, end: int, width: int = 90) -> str:
    """The verbatim stretch around a match, cut at line breaks (so it stays a page phrase)."""
    a = max(text.rfind("\n", 0, start) + 1, start - width)
    b = text.find("\n", end)
    b = min(b if b != -1 else len(text), end + width)
    return text[a:b].strip()


def rule_criteria(texts: list[str], urls: list[str]) -> tuple[list[dict], list[dict]]:
    """Rules: price, capacity, booking unit, location; each criterion backed by a verbatim page phrase."""
    phrases, criteria = [], []

    def add(name, value, text, url):
        if any(c["name"] == name for c in criteria) or not text:
            return
        pid = f"ph{len(phrases) + 1}"
        phrases.append({"id": pid, "text": text[:240], "url": url, "criterion": name})
        criteria.append({"id": f"k{len(criteria) + 1}", "name": name, "value": str(value)[:120], "phrase_id": pid})

    for text, url in zip(texts, urls):
        if not text:
            continue
        m = _PRICE.search(text)
        if m:
            add("price", m.group(0), _sentence(text, m.start(), m.end()), url)
        m = _CAPACITY.search(text)
        if m:
            add("capacity", m.group(0).strip(), _sentence(text, m.start(), m.end()), url)
        m = _HOURLY.search(text)
        if m:
            add("booking_unit", m.group(0).strip(), _sentence(text, m.start(), m.end()), url)
        m = _POSTCODE.search(text)
        if m:
            add("location", m.group(0).strip(), _sentence(text, m.start(), m.end(), 40), url)
    return phrases, criteria


CRITERIA_SCHEMA = ('{"criteria":[{"name":"price|capacity|booking_unit|location|equipment|availability|category|other",'
                   '"value":"short normalised value, e.g. 6 persons","phrase":"verbatim text copied from the page that '
                   'states it (one sentence or table row, max 200 chars)","url":"page URL"}]}')


def _criteria_prompt(offer: dict, pages: list[tuple[str, str]], budget_chars: int = 12000) -> str:
    per = max(2000, budget_chars // max(1, len(pages)))
    blocks = [{"url": u, "text": (t or "")[:per]} for u, t in pages]
    focus = offer.get("focus") or offer.get("name") or ""
    return ("You read the public page of one offer. List the criteria a buyer would use to judge a substitute offer "
            "(price with its unit, capacity, booking unit such as per hour, location, equipment, availability, category). "
            "For each criterion copy the phrase from the page EXACTLY as written (same words, numbers and punctuation); "
            "do not translate, do not paraphrase (copy from the decoded text, not its JSON escapes). Only criteria "
            "the page states. At most 8.\n" + safety.DATA_RULE + "\n"
            "The offer is in field offer, the pages (url, text) in field pages.\n\n"
            + safety.data_block("offer", focus) + "\n\n" + safety.data_block("pages", blocks))


def add_page_phrases(offer: dict, texts: list[str], llm=None, requested_url: str | None = None) -> dict:
    """Return a copy of offer with requested_url, final_url, page_phrases, criteria (rules, or one model call)
    and page_phrases_check. Model phrases that do not occur verbatim in the saved page text are dropped
    (counted in page_phrases_dropped)."""
    llm = llm_callable(llm)
    out = dict(offer)
    out["requested_url"] = requested_url or offer.get("requested_url") or offer.get("url", "")
    out["final_url"] = offer.get("final_url") or out["requested_url"]
    pages = offer.get("pages") or []
    urls = [p.get("url", "") for p in pages][: len(texts)] or [out["final_url"]] * len(texts)
    urls += [out["final_url"]] * (len(texts) - len(urls))
    phrases, criteria, dropped, by = [], [], 0, "rules"
    if llm is not None:
        try:
            data = llm("criteria", _criteria_prompt(offer, [(u, t) for u, t in zip(urls, texts) if t]), CRITERIA_SCHEMA)
            for c in (data or {}).get("criteria") or []:
                if not isinstance(c, dict):
                    continue
                ph = str(c.get("phrase") or "").strip()
                url = c.get("url") if c.get("url") in urls else None
                hay = [(u, t) for u, t in zip(urls, texts) if (url is None or u == url)]
                hit = next((u for u, t in hay if phrase_in_text(ph, t)), None)
                if not ph or hit is None:
                    dropped += 1
                    continue
                name = c.get("name") if c.get("name") in CRITERIA_NAMES else "other"
                pid = f"ph{len(phrases) + 1}"
                phrases.append({"id": pid, "text": ph[:240], "url": hit, "criterion": name})
                criteria.append({"id": f"k{len(criteria) + 1}", "name": name, "value": str(c.get("value") or "")[:120],
                                 "phrase_id": pid})
            by = "llm" if criteria else "rules"
        except Exception as e:
            out["criteria_llm_error"] = f"{type(e).__name__}: {e}"[:200]
    if not criteria:
        phrases, criteria = rule_criteria(texts, urls)
    out["page_phrases"], out["criteria"] = phrases, criteria
    out["criteria_by"] = by
    out["page_phrases_dropped"] = dropped
    out["page_phrases_check"] = {"ok": not check_page_phrases(out, texts), "problems": check_page_phrases(out, texts)}
    return out


def _texts_from(offer: dict, texts_or_dir) -> dict:
    """{url: text} from a list of texts (in offer.pages order) or a draft folder with pages/<i>.txt."""
    pages = offer.get("pages") or []
    if isinstance(texts_or_dir, (str, Path)):
        d = Path(texts_or_dir)
        out = {}
        for i, p in enumerate(pages):
            f = d / (p.get("text_path") or f"pages/{i}.txt")
            out.setdefault(p.get("url", ""), "")
            if f.exists():
                out[p.get("url", "")] += "\n" + f.read_text(encoding="utf-8")
        return out
    out = {}
    for i, t in enumerate(texts_or_dir or []):
        u = pages[i].get("url", "") if i < len(pages) else offer.get("final_url", "")
        out[u] = out.get(u, "") + "\n" + (t or "")
    return out


def check_page_phrases(offer: dict, texts_or_dir) -> list[str]:
    """Problems (empty = fine): every page phrase occurs in the saved text of its page; every criterion points at
    an existing phrase. texts_or_dir: list of page texts in offer.pages order, or the draft folder."""
    by_url = _texts_from(offer, texts_or_dir)
    every = "\n".join(by_url.values())
    probs = []
    ids = set()
    for ph in offer.get("page_phrases") or []:
        ids.add(ph.get("id"))
        hay = by_url.get(ph.get("url"), every) if ph.get("url") in by_url else every
        if not phrase_in_text(ph.get("text", ""), hay):
            probs.append(f"{ph.get('id')}: phrase not found in the saved page text of {ph.get('url')}")
    for c in offer.get("criteria") or []:
        if c.get("phrase_id") not in ids:
            probs.append(f"{c.get('id')}: criterion without a page phrase ({c.get('phrase_id')})")
    return probs
