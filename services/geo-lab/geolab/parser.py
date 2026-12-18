"""Answer parser: raw engine answer -> parsed record (DESIGN section 5). Pure, deterministic, no model.

Copes with numbered lists, bullets with bold names, one heading per item ("### 1. Name"), markdown tables
and prose ("X, Y and Z are popular"), in English, German and Russian.

Brand candidates: item heads, bold spans, link texts, table first columns, guillemets and prose
enumerations; generic heads (Price, Tips, Fazit, Итог ...) are filtered. position = order of first
appearance. Cited URLs: markdown links, bare URLs, a sources section and answer["citations"].
The offer is found by aliases, name and domain: case-insensitive, diacritics folded, word boundaries.
A link whose visible text is a URL or a domain (citation chip) is a citation, not a mention.
"""
import functools
import re
import unicodedata
from urllib.parse import urlparse

PARSER_VERSION = "d2-parser-0.4"  # 0.4: dates, field labels, intro mentions after list items, offer not recognised
# 0.3 (b2-parser-0.3)  # 0.3: declared look-alikes, identity (clean / fused / lookalike_only / none)

# --------------------------------------------------------------------------- folding


def fold(s):
    """Casefold, fold diacritics (ü->u, é->e, й->и), ß->ss."""
    s = (s or "").replace("ß", "ss").replace("ẞ", "ss")
    s = unicodedata.normalize("NFKD", s)
    s = "".join(ch for ch in s if not unicodedata.combining(ch))
    return s.casefold()


def fold_map(text):
    """Fold text char by char; returns (folded, idx) with idx[i] = index in text of folded char i."""
    out, idx = [], []
    for i, ch in enumerate(text):
        f = fold(ch)
        out.append(f)
        idx.extend([i] * len(f))
    return "".join(out), idx


def norm_key(s):
    """Comparison key: folded, only letters and digits."""
    return re.sub(r"[\W_]+", "", fold(s))


# --------------------------------------------------------------------------- URLs

URL_RE = re.compile(r"https?://[^\s<>()\[\]{}\"'`|]+", re.I)
MD_LINK_RE = re.compile(r"\[([^\]\n]{1,300})\]\(\s*(https?://[^\s)]+)(?:\s+\"[^\"]*\")?\s*\)")
REF_LINK_RE = re.compile(r"^\s*\[([^\]]{1,40})\]:\s*(https?://\S+)", re.M)
DOMAIN_TEXT_RE = re.compile(r"^(?:https?://)?(?:www\.)?[\w\-]+(?:\.[\w\-]+)*\.[a-z]{2,}(?:/\S*)?$", re.I)
_TRAIL = ".,;:!?)]}»”'\""


def clean_url(u):
    u = (u or "").strip()
    while u and u[-1] in _TRAIL:
        if u[-1] == ")" and u.count("(") >= u.count(")"):
            break
        u = u[:-1]
    return u


def domain_of(url):
    try:
        host = urlparse(url if "://" in url else "http://" + url).hostname or ""
    except ValueError:
        return ""
    host = host.lower().rstrip(".")
    if host.startswith("www."):
        host = host[4:]
    return host


def _domain_matches(dom, offer_dom):
    return bool(dom and offer_dom and (dom == offer_dom or dom.endswith("." + offer_dom)))


# --------------------------------------------------------------------------- offer matching

GENERIC = set("""
price prices pricing cost costs fee fees budget location locations address area lage standort preis preise kosten
gebühr gebuehr adresse anfahrt цена цены стоимость расположение адрес локация
tips tip hinweis hinweise tipps совет советы note notes anmerkung примечание important wichtig важно
summary conclusion fazit zusammenfassung итог итоги вывод выводы резюме overview überblick ueberblick обзор
sources source references reference citations quellen quelle literatur источники источник ссылки links
pros cons vorteile nachteile плюсы минусы advantages disadvantages benefits drawbacks
bottom line key takeaways takeaway verdict recommendation recommendations empfehlung empfehlungen рекомендация рекомендации
features feature highlights highlight leistungen angebot angebote services service услуги особенности
best for ideal for geeignet для why warum почему how wie как what was что when wann когда where wo где
opening hours öffnungszeiten oeffnungszeiten hours часы работы contact kontakt контакты website webseite сайт
membership mitgliedschaft членство quality qualität qualitaet качество equipment ausstattung оборудование
community gemeinschaft сообщество atmosphere atmosphäre атмосфера reviews bewertungen отзывы rating ratings
availability verfügbarkeit доступность accessibility erreichbarkeit transport verkehrsanbindung transportation
option options optionen вариант варианты alternative alternatives alternativen альтернативы альтернатива
step schritt шаг example beispiel пример examples beispiele примеры faq disclaimer haftungsausschluss
yes no ja nein да нет here hier здесь more mehr подробнее details detail info information informationen информация
name brand marke provider anbieter club clubs verein vereine клуб клубы company firma компания rank platz место
table tabelle таблица comparison vergleich сравнение criteria kriterien критерии criterion kriterium критерий
size größe groesse размер events veranstaltungen мероприятия события activities aktivitäten активности
networking workshops workshop talks meetups meetup projects projekte проекты education bildung образование
students student studierende студенты студентов beginners anfänger новичков research forschung исследования
focus fokus фокус technical technisch технический learning lernen обучение career karriere карьера university universität universitaet uni hochschule университет
cafe café cafes cafés coffeehouse kaffeehaus кафе library libraries bibliothek bibliotheken bücherei библиотека
wifi wi-fi wlan wi fi internet интернет info infos page seite страница guide
book check ask use try visit compare avoid consider look plan skip prüfe achte nutze buche vergleiche frag
проверьте забронируйте сравните
monday tuesday wednesday thursday friday saturday sunday mon tue wed thu fri sat sun weekdays weekends weekend
montag dienstag mittwoch donnerstag freitag samstag sonntag wochenende понедельник вторник среда четверг
пятница суббота воскресенье выходные
january february march april may june july august september october november december
jänner januar februar märz mai juni juli oktober dezember
free kostenlos бесплатно cheap günstig дешево premium luxury affordable expensive teuer дорого
final thoughts in short tl;dr tldr kurz gesagt коротко
""".split())

GENERIC_PHRASES = {fold(x) for x in [
    "bottom line", "key takeaways", "best for", "ideal for", "opening hours", "final thoughts", "in short",
    "in summary", "why it stands out", "what to consider", "how to choose", "things to consider",
    "kurz gesagt", "auf einen blick", "часы работы", "в итоге", "top picks", "quick comparison",
    "at a glance", "best overall", "budget options", "premium options", "honorable mentions",
    "honourable mentions", "other options", "other notable options", "also worth considering",
    "weitere optionen", "другие варианты", "не рекомендуется", "not recommended",
]}

GENERIC_PREFIX_RE = re.compile(
    r"^(best for|ideal for|why|how|what|when|where|tip|note|step|option|schritt|option|вариант|шаг|"
    r"warum|wie|was|wann|почему|как|что|когда|где|for |für |для |if |wenn |если )", re.I)

CITY = set("""
vienna wien вена austria österreich oesterreich osterreich австрия graz linz salzburg innsbruck
berlin munich münchen muenchen munchen hamburg germany deutschland германия europe europa европа
moscow москва russia россия london paris zurich zürich switzerland schweiz
""".split())

COMMON = GENERIC | CITY | set("""
the a an and or of for in at on to with by best top good great new local your our die der das den dem des
und oder für fuer mit im in am bei von zu ein eine einer beste besten gute guten top и или в на для с по лучший лучшие
лучших хороший хорошие популярные popular other others more weitere andere другие also all alle все
""".split())

SECTION_WORDS = set("""tips tipps options optionen alternatives alternativen picks recommendations empfehlungen
overview summary comparison vergleich советы варианты итоги sources quellen faq notes takeaways highlights
considerations criteria kriterien критерии""".split())


def _strong_token(toks):
    """Internal capital or digit, not counting capitals right after a hyphen (Gbit-Internet)."""
    for t in toks:
        for k in range(1, len(t)):
            if (t[k].isupper() and t[k - 1] not in "-–") or t[k].isdigit():
                return True
    return False


CONNECTORS = set("of for de der die das du la le the & and und am an im in at with mit to y и в на".split())

ABSTRACT_SUFFIX_RE = re.compile(r"(ity|ness|tion|sion|ment|ance|ence|ship|ung|heit|keit|schaft|ость|ние|ция|ство)$")

STOPWORDS_LEAD = set(("the a an in at on for with by like such including die der das den im in am bei für mit "
                       "beispiel etwa wie inklusive darunter z.b. в на для с например как").split())


@functools.lru_cache(maxsize=256)
def _offer_regexes(terms_key):
    """terms_key: tuple of (term, case_sensitive). Returns list of (compiled, case_sensitive)."""
    out = []
    for term, cs in terms_key:
        if cs:
            out.append((re.compile(r"(?<![\w])" + re.escape(term) + r"(?![\w])"), True))
            continue
        if "." in term and " " not in term:  # domain: literal
            body = re.escape(term)
        else:
            toks = re.findall(r"\w+", term)
            if not toks:
                continue
            body = r"[\s\-]*".join(re.escape(t) for t in toks)
        out.append((re.compile(r"(?<![\w])" + body + r"(?![\w])"), False))
    return out


def offer_domain(offer):
    dom = (offer or {}).get("domain") or ""
    if not dom:
        dom = domain_of((offer or {}).get("final_url") or (offer or {}).get("url") or "")
    return domain_of(dom) if dom else ""


def _term_keys(raw):
    terms = []
    seen = set()
    for t in raw:
        t = str(t or "").strip()
        f = fold(t)
        if not f or f in GENERIC or f in CITY:
            continue
        if len(re.sub(r"\W", "", f)) <= 3:
            # short acronym: only exact-case match, and only if written as an acronym
            if t.isupper() and len(t) >= 2:
                key = (t, True)
            else:
                continue
        else:
            key = (f, False)
        if key not in seen:
            seen.add(key)
            terms.append(key)
    return terms


def _raw_offer_terms(offer):
    raw = []
    offer = offer or {}
    if offer.get("name"):
        raw.append(offer["name"])
    raw.extend(a for a in (offer.get("aliases") or []) if a)
    dom = offer_domain(offer)
    if dom:
        raw.append(dom)
        label = dom.split(".")[0] if dom.count(".") >= 1 else dom
        if len(label) >= 4:
            raw.append(label)
    return _term_keys(raw)


# --------------------------------------------------------------------------- declared look-alikes
# offer["lookalikes"]: names and domains of other organisations the client declares as easy to confuse with
# the offer (strings, or dicts {"name", "domain", "aliases"}). They are never offer terms; a look-alike is its
# own entity (type "lookalike"), and an answer that presents the offer and a look-alike as one thing is
# "fused_with_lookalike" (identity of the parsed record).


def _lookalike_entries(offer):
    """Declared look-alikes grouped into organisations: [(canonical_name, [strings])]. Plain strings whose
    compact forms contain one another (or a domain label equals a name) are one organisation."""
    groups = []
    for x in (offer or {}).get("lookalikes") or []:
        if isinstance(x, dict):
            strs = [s for s in [x.get("name"), x.get("domain")] + list(x.get("aliases") or []) if s]
            if strs:
                groups.append([str(s).strip() for s in strs])
            continue
        s = str(x or "").strip()
        if not s:
            continue
        c = norm_key(s.split(".")[0] if DOMAIN_TEXT_RE.match(s) and " " not in s else s)
        for g in groups:
            if any(c and (c in norm_key(o.split(".")[0] if DOMAIN_TEXT_RE.match(o) and " " not in o else o)
                          or norm_key(o.split(".")[0] if DOMAIN_TEXT_RE.match(o) and " " not in o else o) in c)
                   for o in g):
                g.append(s)
                break
        else:
            groups.append([s])
    out = []
    for g in groups:
        names = [s for s in g if not (DOMAIN_TEXT_RE.match(s) and " " not in s)]
        out.append(((names or g)[0], g))
    return out


def _raw_lookalike_terms(offer):
    """[(term_key, canonical_name)] of declared look-alikes (names, domains, domain labels)."""
    out = []
    for canon_name, strs in _lookalike_entries(offer):
        raw = []
        for s in strs:
            raw.append(s)
            if DOMAIN_TEXT_RE.match(s) and " " not in s:
                d = domain_of(s)
                label = d.split(".")[0] if d else ""
                if len(label) >= 4:
                    raw.append(label)
        for k in _term_keys(raw):
            out.append((k, canon_name))
    return out


def lookalike_terms(offer):
    """Matching terms of the declared look-alikes, minus any term that is also an offer term."""
    own = set(_raw_offer_terms(offer))
    return tuple(k for k, _ in _raw_lookalike_terms(offer) if k not in own)


def lookalike_names(offer):
    """Canonical names of the declared look-alike organisations."""
    return [c for c, _ in _lookalike_entries(offer)]


def offer_terms(offer):
    """Matching terms of an offer: name, aliases, domain and domain label (without TLD). A term that is a
    declared look-alike, or contains one, is dropped (a look-alike is never an alias of the offer)."""
    terms = _raw_offer_terms(offer)
    if not (offer or {}).get("lookalikes"):
        return tuple(terms)
    la = [k for k, _ in _raw_lookalike_terms(offer)]
    la_set = set(la)
    la_regs = _offer_regexes(tuple(k for k in la if not k[1]))
    keep = []
    for k in terms:
        if k in la_set:
            continue
        if not k[1] and any(rx.search(k[0]) for rx, _ in la_regs):
            continue
        keep.append(k)
    return tuple(keep)


def mask_urls(text):
    """Blank out URL targets, bare URLs and citation chips (links whose text is a URL/domain), keeping
    offsets. Link texts that are names stay visible."""
    chars = list(text)

    def blank(a, b):
        for i in range(a, b):
            if chars[i] != "\n":
                chars[i] = " "

    for m in MD_LINK_RE.finditer(text):
        label = m.group(1).strip()
        if DOMAIN_TEXT_RE.match(label) or re.fullmatch(r"\d{1,3}|source|quelle|источник", label, re.I):
            blank(m.start(), m.end())
        else:
            blank(m.start(2), m.end(2))
    for m in REF_LINK_RE.finditer(text):
        blank(m.start(), m.end())
    for m in URL_RE.finditer(text):
        blank(m.start(), m.end())
    return "".join(chars)


def _all_spans(t, regs, folded_idx=None):
    """All (start, end) matches of compiled term regexes in t (original offsets), sorted."""
    if not regs or not t:
        return []
    folded, idx = folded_idx or fold_map(t)
    out = []
    for rx, cs in regs:
        for m in (rx.finditer(t) if cs else rx.finditer(folded)):
            if m.end() <= m.start():
                continue
            if cs:
                out.append((m.start(), m.end()))
            else:
                out.append((idx[m.start()], idx[m.end() - 1] + 1))
    return sorted(set(out))


def find_lookalikes(text, offer, masked=False):
    """All mentions of declared look-alikes: sorted [(start, end)], longest wins on overlap. URLs ignored
    unless masked=True is passed with a text that keeps them."""
    if not text or not (offer or {}).get("lookalikes"):
        return []
    t = text if masked else mask_urls(text)
    spans = _all_spans(t, _offer_regexes(lookalike_terms(offer)))
    out = []
    for s, e in sorted(spans, key=lambda x: (x[0], -(x[1] - x[0]))):
        if out and s < out[-1][1]:
            if e > out[-1][1]:
                out[-1] = (out[-1][0], e)
            continue
        out.append((s, e))
    return out


def _offer_spans(t, offer, la_spans=None):
    """Offer spans in an already masked text, minus those inside a look-alike span."""
    spans = _all_spans(t, _offer_regexes(offer_terms(offer)))
    if la_spans is None:
        la_spans = find_lookalikes(t, offer, masked=True)
    if la_spans:
        spans = [(s, e) for s, e in spans if not any(ls <= s and e <= le for ls, le in la_spans)]
    return spans


def find_offer(text, offer, masked=False):
    """First offer mention in text: (start, end) in the original text, or None. URLs are ignored, and so is
    a match inside the name of a declared look-alike."""
    if not text:
        return None
    t = text if masked else mask_urls(text)
    spans = _offer_spans(t, offer)
    return spans[0] if spans else None


def matches_lookalike(name, offer):
    """Canonical name of the declared look-alike named in `name`, or None."""
    if not name or not (offer or {}).get("lookalikes"):
        return None
    sp = find_lookalikes(name, offer, masked=True)
    if not sp:
        return None
    s, e = sp[0]
    hit = norm_key(name[s:e])
    for (term, cs), canon_name in _raw_lookalike_terms(offer):
        if (term if cs else norm_key(term)) in (name[s:e] if cs else hit) or norm_key(term) == hit:
            return canon_name
    return lookalike_names(offer)[0]


def matches_offer(name, offer):
    if not name:
        return False
    return find_offer(name, offer, masked=True) is not None


IDENTITY_VALUES = ("clean", "fused_with_lookalike", "lookalike_only", "none")
# words that join two names into one thing ("X / Y", "X (Y)", "X aka Y", "X, auch unter der Marke Y")
FUSION_JOIN_RE = re.compile(
    r"/|\(|\baka\b|a\.k\.a|also known as|known as|also called|formerly|alias\b|brand(?:ed)? as|"
    r"operational (?:student )?club|operativer? (?:studierenden)?club|"
    r"auch (?:unter (?:der marke|dem namen)|bekannt als|genannt|verbunden mit)|unter der marke|bzw\b|"
    r"beziehungsweise|=|также известн|он же|она же")
FUSION_BREAK_RE = re.compile(r",|;|\band\b|\bund\b|\bor\b|\boder\b|\bsowie\b|\bи\b|\bили\b|\bvs\b|\bversus\b")
FUSION_MAX_GAP = 60
_SENT_SPLIT_RE = re.compile(r"(?<=[.!?])\s+(?=[A-ZÄÖÜА-ЯЁ*\[(„\"#])")


def _identity_mask(text):
    """Text with markdown link syntax and emphasis blanked (offsets kept): "[AI Society Vienna](https://x)"
    -> " AI Society Vienna            " ... URL targets are blanked, link labels stay."""
    chars = list(text)

    def blank(a, b):
        for i in range(a, b):
            if chars[i] != "\n":
                chars[i] = " "

    for m in MD_LINK_RE.finditer(text):
        blank(m.start(), m.start(1))
        blank(m.end(1), m.end())
    for m in re.finditer(r"\*\*|__|`|~~|(?<![\w*])\*(?=\S)|(?<=\S)\*(?![\w*])", text):
        blank(m.start(), m.end())
    return "".join(chars)


def identity_of(text, offer, offer_named=None):
    """Identity of one answer with respect to the declared look-alikes:
    (identity, evidence_snippet, lookalike_named, fused_pair) with identity in IDENTITY_VALUES.
    fused_with_lookalike: in one sentence or list head the offer and a look-alike are joined into one thing
    ("/", "(", "aka", "auch unter der Marke", "operational club", ...), or a link names one and points to the
    other's domain. offer_named: the parser's offer_mentioned (computed here when None)."""
    text = text or ""
    if offer_named is None:
        offer_named = find_offer(text, offer) is not None
    if not (offer or {}).get("lookalikes"):
        return ("clean" if offer_named else "none"), None, False, None
    la_named = bool(find_lookalikes(text, offer))
    fused, evidence, pair = False, None, None
    # 1. a link whose text names one and whose target is the other's domain
    odom = offer_domain(offer)
    la_doms = [domain_of(s) for _, strs in _lookalike_entries(offer) for s in strs
               if DOMAIN_TEXT_RE.match(s) and " " not in s]
    la_doms = [d for d in la_doms if d]
    for m in MD_LINK_RE.finditer(text):
        label, dom = m.group(1), domain_of(clean_url(m.group(2)))
        if not dom:
            continue
        lab_la = matches_lookalike(label, offer)
        lab_off = find_offer(label, offer, masked=True) is not None
        if (lab_la and not lab_off and odom and _domain_matches(dom, odom)) or \
                (lab_off and not lab_la and any(_domain_matches(dom, d) for d in la_doms)):
            fused, evidence = True, _snippet(text[text.rfind("\n", 0, m.start()) + 1:
                                                  (text.find("\n", m.end()) + 1 or len(text) + 1) - 1])
            pair = (m.start(), m.start())
            break
    # 2. offer and look-alike joined in one sentence / list head
    if not fused:
        t = _identity_mask(text)
        fm = fold_map(t)
        la_sp = find_lookalikes(t, offer, masked=True)
        if la_sp:
            off_sp = [(s, e) for s, e in _all_spans(t, _offer_regexes(offer_terms(offer)), fm)
                      if not any(ls <= s and e <= le for ls, le in la_sp)]
            folded = fm[0]
            for os_, oe in off_sp:
                for ls, le in la_sp:
                    a, b = (oe, ls) if oe <= ls else (le, os_) if le <= os_ else (None, None)
                    if a is None or b - a > FUSION_MAX_GAP:
                        continue
                    gap = t[a:b]
                    if "\n" in gap or _SENT_SPLIT_RE.search(gap):
                        continue
                    g = re.sub(r"\s+", " ", fold(gap)).strip()
                    if FUSION_BREAK_RE.search(g) or not FUSION_JOIN_RE.search(g):
                        continue
                    fused, pair = True, (min(os_, ls), max(os_, ls))
                    ls0 = t.rfind("\n", 0, min(os_, ls)) + 1
                    le0 = t.find("\n", max(oe, le))
                    le0 = len(t) if le0 < 0 else le0
                    line = t[ls0:le0]
                    lo = min(os_, ls) - ls0
                    st = 0
                    for mm in _SENT_SPLIT_RE.finditer(line):
                        if mm.end() <= lo:
                            st = mm.end()
                    evidence = _snippet(line[st:], 240)
                    break
                if fused:
                    break
            del folded
    if offer_named:
        return ("fused_with_lookalike" if fused else "clean"), evidence, la_named, pair
    if fused:
        return "fused_with_lookalike", evidence, True, pair
    if la_named:
        return "lookalike_only", None, True, None
    return "none", None, False, None


def offer_mentioned(raw_text, offer):
    """Cheap check used by the runner while sampling: is the offer named in the answer text?
    URLs alone do not count (see offer_cited)."""
    return find_offer(raw_text or "", offer) is not None


# --------------------------------------------------------------------------- candidate cleaning

MD_INLINE_RE = re.compile(r"(\*\*|__|`|~~)")
BOLD_RE = re.compile(r"\*\*([^*\n]{1,120}?)\*\*|__([^_\n]{1,120}?)__")
GUILLEMET_RE = re.compile(r"«([^»\n]{1,60})»")
NUM_PREFIX_RE = re.compile(r"^\s*(?:#{1,6}\s*)?(?:\d{1,2}[.)]|[-*•+·])?\s*")
LABEL_SEP_RE = re.compile(r"\s+[-–—|]\s+|:\s|:$|\s\(|\s[–—]|[–—]\s")
SENT_SEP_RE = re.compile(r",\s|\.\s|;\s")
VERB_CUT_RE = re.compile(r"\s(is|are|was|offers|has|provides|hosts|runs|ist|sind|bietet|hat|war|это|является|"
                         r"предлагает|проводит)\s", re.I)
VS_RE = re.compile(r"\s+(?:vs\.?|versus|oder|или|or|против)\s+", re.I)
EMOJI_RE = re.compile(r"^[^\w«\"'(\[]+", re.U)


def _strip_links(s):
    """Replace [text](url) by text; return (text, first_url)."""
    url = None
    m = MD_LINK_RE.search(s)
    if m:
        url = clean_url(m.group(2))
    s = MD_LINK_RE.sub(lambda mm: mm.group(1), s)
    return s, url


def clean_head(s, with_cut=False):
    """Cleaned head of an item: markdown, numbering and emoji removed, cut at the first label separator
    (" - ", ": ", " (") or sentence separator (", ", ". ", a verb). with_cut=True also returns the cut kind
    "label", "sentence" or None (whole text)."""
    s, url = _strip_links(s)
    s = MD_INLINE_RE.sub("", s)
    s = NUM_PREFIX_RE.sub("", s, count=1)
    s = EMOJI_RE.sub("", s)
    s = s.strip()
    cut = None
    ml, ms = LABEL_SEP_RE.search(s), SENT_SEP_RE.search(s)
    mv = VERB_CUT_RE.search(s)
    best = min([m for m in (ml, ms, mv) if m], key=lambda m: m.start(), default=None)
    if best is not None:
        cut = "label" if best is ml else "sentence"
        s = s[:best.start()]
    s = s.strip().strip("*_:;,.!-–—\"'“”„«» ").strip()
    s = re.sub(r"\s+", " ", s)
    if with_cut:
        return s, url, cut
    return s, url


# D2 13.12 (GAPS row 1, eval/parser_accuracy.json): dates and field labels are not brands
MONTHS = {fold(x) for x in """jan feb mar apr may jun jul aug sep sept oct nov dec january february march april june july
august september october november december jän jänner januar februar märz mär mai juni juli okt oktober dez dezember
янв фев мар апр май июн июл авг сен окт ноя дек""".split()}
DATE_FILLER = {"and", "und", "to", "bis", "until", "-", "–", "the", "of", "am", "on", "from", "ab", "и", "по", "с"}
FIELD_LABELS = {fold(x) for x in """info infos eintritt thema einstieg format listing workflows datenschutz termin termine ort zeit
zeiten kosten preis preise anmeldung zielgruppe dauer level niveau inhalt inhalte fokus wann wo wer was voraussetzungen
sprache teilnahme ablauf veranstalter location date time cost price fee entry topic audience duration venue
registration signup language requirements organiser organizer host""".split()}
EVENT_LEAD = {"next", "upcoming", "nachste", "nachstes", "nachster", "kommende", "kommender", "als", "workshop",
              "webinar", "vortrag", "seminar"}
NOT_RECOGNISED_RE = re.compile(
    r"(couldn'?t find|could not find|can'?t find|cannot find|found nothing|no (?:reliable |verified |specific )?"
    r"information|don'?t have (?:any )?(?:reliable |specific |verified )?information|not familiar with|"
    r"nothing reliable|unable to find|couldn'?t identify|konnte (?:nichts|kein\w*)|nichts (?:verlässliches|"
    r"gesichertes|gefunden)|keine (?:verlässlichen |gesicherten |näheren )?informationen|kenne \S+(?: \S+)? nicht|"
    r"nicht finden|не наш[её]л|не удалось найти|нет (?:надёжной |достоверной )?информации)", re.I)


def _is_date(ftoks):
    if not any(t in MONTHS for t in ftoks):
        return False
    return all(t in MONTHS or t in DATE_FILLER or re.fullmatch(r"\d{1,4}(?:st|nd|rd|th|\.)?", t) for t in ftoks)


PRICE_RE = re.compile(r"\d\s*(?:/|€|eur\b|euro|%|x\b|h\b)|[€$£]|/(?:day|tag|month|monat|h|hour|std|день|мес)", re.I)


def is_brandlike(name, offer=None, allow_domain=False):
    """Conservative filter: does a cleaned head look like a brand / organisation name?"""
    if not name:
        return False
    if offer is not None and matches_offer(name, offer):
        # "Direkt auf saii.at nachsehen" is an instruction that contains the offer's domain, not a list head
        return not (re.search(r"\w\.[a-z]{2,}\b", name) and len(name.split()) > 2)
    if len(name) < 2 or len(name) > 60:
        return False
    if name.endswith("?"):
        return False
    if URL_RE.match(name):
        return False
    if DOMAIN_TEXT_RE.match(name) and not (allow_domain and "/" not in name):
        return False  # a bare domain is a source, not a brand (except as a list head: "Postservice.at")
    if PRICE_RE.search(name):
        return False
    toks = re.findall(r"[\w'’&+.]+", name)
    if not toks or len(toks) > 6:
        return False
    letters = sum(ch.isalpha() for ch in name)
    if letters < 2:
        return False
    f = fold(name)
    if f in GENERIC or f in CITY or f in GENERIC_PHRASES:
        return False
    if GENERIC_PREFIX_RE.match(f) and not any(ch.isupper() for ch in name[1:]):
        return False
    if re.match(r"^(option|step|schritt|вариант|шаг|platz|place|tier)\s*\d+", f):
        return False
    ftoks = [fold(t).strip("'’.") for t in toks]
    if all(t in COMMON or t.isdigit() for t in ftoks):
        return False
    if _is_date(ftoks):
        return False  # "Dec 18", "Dec 24 and Jan 6", "Jänner 2027"
    if all(t in FIELD_LABELS or t in CONNECTORS for t in ftoks) and any(t in FIELD_LABELS for t in ftoks):
        return False  # field labels: "Eintritt", "Thema", "Ort", "Info & Anmeldung"
    if ftoks[0] in EVENT_LEAD and len(ftoks) >= 2 and (not _strong_token(toks[1:]) or re.search("[„“\"«]", name)):
        return False  # "Next Free Beginner Workshop", "Workshop „Wissenschaftlich Schreiben mit KI"
    if len(toks) >= 3 and sum(1 for t in toks[1:] if t[:1].isalpha() and t[:1].islower()
                              and fold(t) not in CONNECTORS) >= 2:
        return False  # a description: "BWL-Studierende ohne tiefen Coding-Hintergrund"
    if any(t in SECTION_WORDS for t in ftoks) and not _strong_token(toks):
        return False
    if not any(ch.isupper() for ch in name) and not any(ch.isdigit() for ch in name):
        return False
    if toks[0][:1].islower() and not _strong_token(toks[:1]):
        return False  # "welcher Bezirk", "guest services page"
    if len(toks) == 1 and ABSTRACT_SUFFIX_RE.search(ftoks[0]) and not any(ch.isupper() for ch in name[1:]):
        return False
    # descriptive phrase: a lowercase content word after the first token ("Internet speed", "Free city
    # Wi-Fi", "University of Vienna libraries"), unless the first token is a strong name (meins01, McFit)
    if len(toks) >= 2 and not any(ch.isupper() or ch.isdigit() for ch in toks[0][1:]):
        if any(t[:1].islower() and fold(t) not in CONNECTORS for t in toks[1:] if t[:1].isalpha()):
            return False
    return True


def _strong_name(name):
    """Name with an internal capital or a digit (McFit, FitHaus, Sektor5) or several capitalised tokens."""
    toks = name.split()
    if _strong_token(toks):
        return True
    return len([t for t in toks if t[:1].isupper()]) >= 2


# --------------------------------------------------------------------------- structure

LINE_RE = re.compile(r"[^\n]*\n?")
HEADING_RE = re.compile(r"^(#{1,6})\s+(.*)$")
NUMBERED_RE = re.compile(r"^(\d{1,2})[.)]\s+(.*)$")
BULLET_RE = re.compile(r"^[-*•+·]\s+(.*)$")
TABLE_SEP_RE = re.compile(r"^\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)*\|?\s*$")
SOURCES_HEAD_RE = re.compile(
    r"^\s*(?:#{1,6}\s*)?(?:\*\*|__)?\s*(sources|source|references|citations|quellen|quelle|literatur|"
    r"источники|ссылки|links|further reading|weiterführende links)\s*(?:\*\*|__)?\s*:?\s*(?:\*\*|__)?\s*$", re.I)
BOLD_PARA_HEAD_RE = re.compile(r"^(?:\*\*|__)([^*_\n]{1,80})(?:\*\*|__)\s*:?\s*$")

NAME_TOKEN = r"(?:[A-ZÄÖÜÀ-ÞА-ЯЁ][\w’'&+.\-]*[\w+]|[A-ZА-ЯЁ](?:\d+)?)"
NAME_RE = NAME_TOKEN + r"(?:\s+(?:(?:of|for|de|der|the|&)\s+)?" + NAME_TOKEN + r"){0,4}"
CONJ = r"(?:and|und|or|oder|sowie|und auch|и|или|а также|&)"
ENUM_RE = re.compile(r"(?<![\w])(" + NAME_RE + r")((?:\s*,\s*" + NAME_RE + r")+(?:\s*,?\s*" + CONJ + r"\s+"
                     + NAME_RE + r")?|\s+" + CONJ + r"\s+" + NAME_RE + r")")
NAME_ONLY_RE = re.compile(NAME_RE)


def _lines(text):
    pos = 0
    out = []
    for raw in text.split("\n"):
        out.append((pos, raw))
        pos += len(raw) + 1
    return out


def _split_cells(row):
    r = row.strip()
    if r.startswith("|"):
        r = r[1:]
    if r.endswith("|"):
        r = r[:-1]
    return [c.strip() for c in r.split("|")]


def _strip_lead_stopwords(name):
    toks = name.split()
    while toks and fold(toks[0]) in STOPWORDS_LEAD:
        toks = toks[1:]
    while toks and fold(toks[-1]) in STOPWORDS_LEAD:
        toks = toks[:-1]
    return " ".join(toks)


class _Cands:
    def __init__(self, offer, lang="en"):
        self.offer = offer
        self.lang = lang
        self.items = {}  # key -> dict

    def add(self, name, offset, source, url=None, snippet="", force=False, allow_domain=False, strict=False,
            alts=None):
        name = (name or "").strip()
        if not name:
            return
        parts = VS_RE.split(name)
        if len(parts) > 1:
            for k, part in enumerate(parts):
                self.add(part.strip(" .:"), offset + k, source, url if k == 0 else None, snippet, force,
                         allow_domain, strict)
            return
        if not force and not is_brandlike(name, self.offer, allow_domain=allow_domain):
            return
        if strict and not _strong_name(name) and not matches_offer(name, self.offer) \
                and norm_key(name) not in self.items:
            return  # German inline text: capitalised nouns are not names
        alts = [a for a in (alts or []) if a and norm_key(a) != norm_key(name) and is_brandlike(a, self.offer)]
        if (self.offer or {}).get("lookalikes"):
            la = matches_lookalike(name, self.offer) or next(
                (x for x in (matches_lookalike(a, self.offer) for a in alts) if x), None)
            if la:
                self._add_lookalike(la, name, alts, offset, source, url, snippet)
                return
        is_offer = matches_offer(name, self.offer) or any(matches_offer(a, self.offer) for a in alts)
        if is_offer:
            # the offer is named by the part that matches it ("X / SAII" -> "SAII"); other names of the head
            # never become offer names (an undeclared look-alike would otherwise turn into the offer entity)
            if not matches_offer(name, self.offer):
                name = next(a for a in alts if matches_offer(a, self.offer))
            alts = [a for a in alts if matches_offer(a, self.offer) and norm_key(a) != norm_key(name)]
        key = "__offer__" if is_offer else norm_key(name)
        if not key:
            return
        cur = self.items.get(key)
        if cur is None or offset < cur["offset"]:
            prev_url = cur["url"] if cur else None
            prev_alts = cur["alt_names"] if cur else []
            self.items[key] = {"name_raw": name, "offset": offset, "source": source, "url": url or prev_url,
                               "snippet": snippet, "is_offer": is_offer,
                               "alt_names": prev_alts + [a for a in alts if a not in prev_alts]}
        else:
            if url and not cur["url"]:
                cur["url"] = url
            cur["alt_names"] += [a for a in alts if a not in cur["alt_names"]]

    def _add_lookalike(self, la, name, alts, offset, source, url, snippet):
        """A head that names a declared look-alike: the look-alike becomes its own candidate (canonical name,
        is_lookalike); if the same head also names the offer ("AI Society Vienna / SAII"), the offer is added
        too, at the same slot, and the look-alike is marked fused (it shares the offer's position)."""
        offer = self.offer
        off_label = None
        if find_offer(name, offer, masked=True):
            s, e = find_offer(name, offer, masked=True)
            off_label = name if not matches_lookalike(name, offer) else name[s:e]
        else:
            off_label = next((a for a in alts if matches_offer(a, offer) and not matches_lookalike(a, offer)), None)
        key = "__la__" + norm_key(la)
        cur = self.items.get(key)
        if cur is None or offset < cur["offset"]:
            self.items[key] = {"name_raw": la, "offset": offset, "source": source,
                               "url": url if not off_label else None, "snippet": snippet, "is_offer": False,
                               "is_lookalike": True, "matched": name, "fused": bool(off_label), "alt_names": []}
        elif off_label:
            cur["fused"] = True
        if off_label:
            off_alts = [a for a in alts if a != off_label and not matches_lookalike(a, offer)]
            cur = self.items.get("__offer__")
            if cur is None or offset < cur["offset"]:
                prev_alts = cur["alt_names"] if cur else []
                self.items["__offer__"] = {"name_raw": off_label, "offset": offset, "source": source,
                                           "url": url or (cur or {}).get("url"), "snippet": snippet,
                                           "is_offer": True,
                                           "alt_names": prev_alts + [a for a in off_alts if a not in prev_alts]}


def _snippet(s, n=200):
    s, _ = _strip_links(s)
    s = MD_INLINE_RE.sub("", s)
    s = re.sub(r"\s+", " ", s).strip()
    return s[:n]


_DE_MARK = set("der die das und ist mit für nicht ein eine sind auch zu von im den dem sich bei oder wie".split())
_EN_MARK = set("the and is with for are of to a an it this that be or as".split())


def guess_lang(text):
    """Rough language guess (en/de/ru) from function words and script; used only for prose rules."""
    t = text or ""
    cyr = sum(1 for ch in t if "\u0400" <= ch <= "\u04ff")
    lat = sum(1 for ch in t if ch.isascii() and ch.isalpha())
    if cyr > lat:
        return "ru"
    toks = re.findall(r"[a-zäöüß]+", t.lower())
    de = sum(1 for x in toks if x in _DE_MARK)
    en = sum(1 for x in toks if x in _EN_MARK)
    return "de" if de > en else "en"


def _prose_candidates(text, offset, cands, snippet):
    masked = mask_urls(text)
    lang = cands.lang
    for m in ENUM_RE.finditer(masked):
        seg = m.group(0)
        names = []
        for nm in NAME_ONLY_RE.finditer(seg):
            name = _strip_lead_stopwords(nm.group(0))
            if not name:
                continue
            start = m.start() + nm.start()
            if lang == "de":
                # German capitalises nouns: in prose only names that look like names count, and the first
                # word of a sentence only with an internal capital or digit
                before = masked[:start].rstrip()
                sent_start = (not before) or before[-1] in ".!?:;\n"
                if not _strong_name(name) or (sent_start and not any(
                        ch.isupper() or ch.isdigit() for ch in name.split()[0][1:])):
                    if norm_key(name) not in cands.items:
                        continue
            names.append((name, start))
        if len(names) < 2:
            continue
        for name, start in names:
            cands.add(name, offset + start, "prose", snippet=snippet)
    for m in GUILLEMET_RE.finditer(text):
        cands.add(m.group(1), offset + m.start(), "prose", snippet=snippet)


def _inline_candidates(text, offset, cands, source, snippet, skip_until=0):
    """Bold spans and link texts inside a piece of text."""
    for m in BOLD_RE.finditer(text):
        if m.start() < skip_until:
            continue
        inner = m.group(1) or m.group(2)
        inner_txt, url = _strip_links(inner)
        nm, _ = clean_head(inner_txt)
        if inner_txt.strip().endswith(":") and not matches_offer(nm, cands.offer):
            continue  # label like **Price:**
        cands.add(nm, offset + m.start(), source, url=url, snippet=snippet, strict=cands.lang == "de")
    for m in MD_LINK_RE.finditer(text):
        if m.start() < skip_until:
            continue
        label = m.group(1).strip()
        if DOMAIN_TEXT_RE.match(label):
            continue
        nm, _ = clean_head(label)
        cands.add(nm, offset + m.start(), source, url=clean_url(m.group(2)), snippet=snippet,
                  strict=cands.lang == "de")


# --------------------------------------------------------------------------- main


def _collect_urls(text, answer):
    urls = []
    for m in MD_LINK_RE.finditer(text):
        urls.append(clean_url(m.group(2)))
    for m in REF_LINK_RE.finditer(text):
        urls.append(clean_url(m.group(2)))
    for m in URL_RE.finditer(text):
        urls.append(clean_url(m.group(0)))
    for c in (answer.get("citations") or []):
        u = c.get("url") if isinstance(c, dict) else c
        if u:
            urls.append(clean_url(u))
    seen, out = set(), []
    for u in urls:
        if u and u not in seen and domain_of(u):
            seen.add(u)
            out.append(u)
    return out


ALT_PAREN_RE = re.compile(r"^\s*\(([^()\n]{2,40})\)")


def _alt_names(head_txt, after):
    """Split "WorkZoku / Zoku Vienna" into name and alternative names; a parenthesised single name right
    after the head ("Zoku Vienna (WorkZoku)") is an alternative name too."""
    alts = []
    txt = head_txt
    cut = txt.find("(")
    base, rest = (txt, "") if cut < 0 else (txt[:cut], txt[cut:])
    if " / " in base:
        parts = [p.strip() for p in base.split(" / ") if p.strip()]
        if len(parts) >= 2:
            base, alts = parts[0] + " ", [p for p in parts[1:] if "(" not in p and ")" not in p]
            txt = base + rest
    m = re.search(r"\(([^()]{2,40})\)\s*:?\s*$", txt.strip()) or ALT_PAREN_RE.match(after or "")
    if m:
        inner = m.group(1).strip()
        if len(inner.split()) <= 2 and _strong_name(inner):
            alts.append(inner)
    return txt, alts


def _item(st):
    """(kind, body, level) for a heading or list line, else None."""
    hm = HEADING_RE.match(st)
    if hm:
        return "headings", hm.group(2), len(hm.group(1))
    m = NUMBERED_RE.match(st)
    if m:
        return "numbered", m.group(2), None
    m = BULLET_RE.match(st)
    if m:
        return "bulleted", m.group(1), None
    return None


def _head_of(body):
    """(head_text, end_offset_in_body, plain) of a list item / heading body."""
    bm = re.match(r"^\s*(?:\*\*|__)(.+?)(?:\*\*|__)", body)
    if bm:
        return bm.group(1), bm.end(), False
    lm = re.match(r"^\s*\[([^\]]+)\]\((https?://[^)\s]+)\)", body)
    if lm:
        return body[:lm.end()], lm.end(), False
    return body, 0, True


def _section_titles(lines, min_indent, offer):
    """Line indexes of headings / bold paragraph heads that title a following list or table which
    itself names brands (then the title is a section, e.g. "**Good options for a day pass**")."""
    out = {}
    n = len(lines)
    for i, (_, raw) in enumerate(lines):
        st = raw.strip()
        if not st:
            continue
        is_head = bool(HEADING_RE.match(st)) or bool(BOLD_PARA_HEAD_RE.match(st))
        if not is_head:
            continue
        j = i + 1
        while j < n and not lines[j][1].strip():
            j += 1
        found_list = False
        brandy = False
        while j < n:
            st2 = lines[j][1].strip()
            if not st2:
                j += 1
                continue
            if HEADING_RE.match(st2) or BOLD_PARA_HEAD_RE.match(st2):
                break
            if st2.startswith("|"):
                found_list = True
                cells = _split_cells(st2)
                if cells and not TABLE_SEP_RE.match(st2) and is_brandlike(clean_head(cells[0])[0], offer):
                    brandy = True
                j += 1
                continue
            it = _item(st2)
            if not it:
                if not found_list and st2.endswith(":") and j - i <= 3:
                    j += 1  # intro line of the list ("Best if you need calls:")
                    continue
                break
            found_list = True
            head_txt, _, plain = _head_of(it[1])
            nm, _, cut = clean_head(head_txt, with_cut=True)
            if not (plain and cut == "sentence") and is_brandlike(nm, offer):
                brandy = True
                break
            j += 1
        if found_list and brandy:
            out[i] = True
    return out


def parse_answer(answer, offer, entities=None):
    """Parse one answer dict (DESIGN answers schema) into the parsed schema. Pure function."""
    text = answer.get("raw_text") or ""
    offer = offer or {}
    cands = _Cands(offer, guess_lang(text))
    counts = {"numbered": 0, "bulleted": 0, "headings": 0, "table": 0, "prose": 0}
    in_sources = False
    lines = _lines(text)
    min_indent = None
    for _, raw in lines:
        st = raw.lstrip()
        if NUMBERED_RE.match(st) or BULLET_RE.match(st):
            ind = len(raw) - len(st)
            min_indent = ind if min_indent is None else min(min_indent, ind)
    section = _section_titles(lines, min_indent, offer)
    skip_spans = []
    i = 0
    while i < len(lines):
        off, raw = lines[i]
        st = raw.strip()
        lead = len(raw) - len(raw.lstrip())
        if not st:
            i += 1
            continue
        if SOURCES_HEAD_RE.match(st):
            in_sources = True
            skip_spans.append((off, off + len(raw)))
            i += 1
            continue
        hm = HEADING_RE.match(st)
        if in_sources and hm:
            in_sources = False
        if in_sources:
            skip_spans.append((off, off + len(raw)))
            i += 1
            continue
        # table block
        if st.startswith("|") and i + 1 < len(lines) and TABLE_SEP_RE.match(lines[i + 1][1].strip()):
            header = _split_cells(st)
            rows = []
            j = i + 2
            while j < len(lines) and lines[j][1].strip().startswith("|"):
                rows.append((lines[j][0], _split_cells(lines[j][1])))
                j += 1
            col = 0
            first = [r[1][0] if r[1] else "" for r in rows]
            numeric = [re.fullmatch(r"\s*#?\d{1,2}\.?\s*", MD_INLINE_RE.sub("", x or "")) for x in first]
            if rows and sum(1 for x in numeric if x) >= max(1, len(rows) // 2) and len(header) > 1:
                col = 1
            for roff, cells in rows:
                if len(cells) <= col:
                    continue
                nm, url = clean_head(cells[col])
                snip = _snippet(" | ".join(cells))
                before = len(cands.items)
                cands.add(nm, roff, "table", url=url, snippet=snip)
                if len(cands.items) > before:
                    counts["table"] += 1
                _inline_candidates(" | ".join(cells[col + 1:]), roff + 1, cands, "table", snip)
            i = j
            continue
        item = _item(st)
        if item:
            kind, body, level = item
            nested = (kind != "headings" and min_indent is not None and lead > min_indent)
            body_off = off + raw.find(body) if body else off
            snippet = _snippet(body)
            head_txt, head_end, plain_head = _head_of(body)
            head_txt, alts = _alt_names(head_txt if not plain_head else head_txt, body[head_end:])
            name, url, cut = clean_head(head_txt, with_cut=True)
            numbered_heading = False
            if kind == "headings":
                numbered_heading = bool(re.match(r"^\d{1,2}[.)]\s*", name))
                name = re.sub(r"^\d{1,2}[.)]\s*", "", name)
            take = True
            label_head = (not plain_head) and (head_txt.rstrip().endswith(":") or body[head_end:head_end + 1] == ":")
            if nested and (plain_head or label_head):
                take = False  # nested attribute items ("Price: 20 EUR", "**Zeiten:** Mo-Fr")
            elif kind == "headings" and (section.get(i) or
                                         (level <= 2 and len(name.split()) > 4 and not numbered_heading)):
                take = False  # section title above a list of brands
            elif plain_head and cut == "sentence" and not (_strong_name(name) or matches_offer(name, offer)):
                take = False  # "Prices may exclude VAT, ..." is a sentence, not a name
            if take:
                before = len(cands.items)
                cands.add(name, off + lead, kind, url=url, snippet=snippet, allow_domain=True, alts=alts)
                if len(cands.items) > before:
                    counts[kind] += 1
            if not nested:
                _inline_candidates(body, body_off, cands, kind, snippet, skip_until=head_end)
                if kind != "headings":
                    _prose_candidates(body[head_end:], body_off + head_end, cands, snippet)
            i += 1
            continue
        # paragraph line
        bph = BOLD_PARA_HEAD_RE.match(st)
        if bph:
            if not section.get(i):
                nm, url = clean_head(bph.group(1))
                before = len(cands.items)
                cands.add(nm, off + lead, "headings", url=url, snippet=_snippet(st))
                if len(cands.items) > before:
                    counts["headings"] += 1
            i += 1
            continue
        before = len(cands.items)
        _inline_candidates(raw, off, cands, "prose", _snippet(st))
        _prose_candidates(raw, off, cands, _snippet(st))
        counts["prose"] += len(cands.items) - before
        i += 1

    # the offer, if named in the text but not caught as a candidate
    span = find_offer(text, offer)
    if span and "__offer__" not in cands.items:
        s, e = span
        ls = text.rfind("\n", 0, s) + 1
        le = text.find("\n", e)
        le = len(text) if le < 0 else le
        cands.items["__offer__"] = {"name_raw": text[s:e], "offset": s, "source": "mention", "url": None,
                                    "snippet": _snippet(text[ls:le]), "is_offer": True, "alt_names": []}
    elif span and cands.items["__offer__"]["offset"] > span[0]:
        cands.items["__offer__"]["offset"] = span[0]

    has_la = bool(offer.get("lookalikes"))
    identity, id_evidence, la_named, pair = identity_of(text, offer, "__offer__" in cands.items)
    if pair and identity == "fused_with_lookalike" and "__offer__" in cands.items:
        # fused in one line: the look-alike shares the offer's slot (one list item, one position)
        ls0 = text.rfind("\n", 0, pair[0]) + 1
        le0 = text.find("\n", pair[1])
        le0 = len(text) if le0 < 0 else le0
        oc = cands.items["__offer__"]
        for c in cands.items.values():
            if c.get("is_lookalike") and ls0 <= c["offset"] <= le0 and ls0 <= oc["offset"] <= le0:
                slot = min(c["offset"], oc["offset"])
                c["offset"] = oc["offset"] = slot
                c["fused"] = True
    # intro mentions (prose before the first list item of a list answer: "whether you study at WU Vienna") rank
    # after the list items; the offer keeps its place (D2 13.12, EXPERT_GEO finding 5)
    struct_src = ("table", "headings", "numbered", "bulleted")
    list_start = None
    if sum(counts[k] for k in struct_src) >= 2:
        offs = [c["offset"] for c in cands.items.values() if c["source"] in struct_src]
        list_start = min(offs) if offs else None
    for c in cands.items.values():
        c["intro"] = bool(list_start is not None and c["offset"] < list_start and c["source"] == "prose"
                          and not c.get("is_offer"))
    # the engine says it knows nothing about the offer: named (echoed) but not ranked
    recognised = True
    if "__offer__" in cands.items:
        sp = find_offer(text, offer)
        if sp:
            ss = max(text.rfind(ch, 0, sp[0]) for ch in ".!?\n") + 1
            ends = [i for i in (text.find(ch, sp[1]) for ch in ".!?\n") if i >= 0]
            se = min(ends) if ends else len(text)
            if NOT_RECOGNISED_RE.search(text[ss:se]):
                recognised = False
                del cands.items["__offer__"]
                for c in cands.items.values():
                    c.pop("fused", None)
    ordered = sorted(cands.items.values(), key=lambda c: (c["intro"], c["offset"], bool(c.get("is_lookalike")),
                                                          c["name_raw"]))
    alias_map = _entity_alias_map(entities)
    brands = []
    pos = 0
    for c in ordered:
        shared = (c.get("is_lookalike") and c.get("fused") and brands and brands[-1]["is_offer"]
                  and brands[-1]["offset"] == c["offset"])
        if not shared:
            pos += 1
        eid = alias_map.get(norm_key(c["name_raw"])) if alias_map else None
        b = {"name_raw": c["name_raw"], "entity_id": eid, "position": pos, "is_offer": c["is_offer"],
             "snippet": c["snippet"], "url": c["url"], "source": c["source"], "offset": c["offset"],
             "alt_names": c.get("alt_names", [])}
        if c.get("intro"):
            b["intro"] = True
        if has_la:
            b["is_lookalike"] = bool(c.get("is_lookalike"))
            if c.get("is_lookalike"):
                b["fused_with_offer"] = bool(shared)
                b["matched"] = c.get("matched")
        brands.append(b)
    offer_pos = next((b["position"] for b in brands if b["is_offer"]), None)
    if has_la and any(b.get("is_lookalike") for b in brands):
        la_named = True
        if identity == "none":
            identity = "lookalike_only"
    if not recognised:
        identity = "lookalike_only" if la_named else "none"
    urls = _collect_urls(text, answer)
    domains = []
    for u in urls:
        d = domain_of(u)
        if d and d not in domains:
            domains.append(d)
    odom = offer_domain(offer)
    order = ["table", "headings", "numbered", "bulleted"]
    structural = [k for k in order if counts[k] >= 2]
    if structural:
        style = max(structural, key=lambda k: (counts[k], -order.index(k)))
    elif counts["prose"] > 0:
        style = "prose"
    elif any(counts[k] for k in order):
        style = max(order, key=lambda k: (counts[k], -order.index(k)))
    else:
        style = _structure_style(lines)
    return {
        "answer_id": answer.get("answer_id", ""),
        "prompt_id": answer.get("prompt_id"),
        "engine": answer.get("engine"),
        "parser_version": PARSER_VERSION,
        "list_style": style,
        "brands": brands,
        "n_brands": len(brands),
        "offer_mentioned": offer_pos is not None or not recognised,
        "offer_recognised": recognised if (offer_pos is not None or not recognised) else None,
        "list_start": list_start,
        "offer_position": offer_pos,
        "offer_in_top3": offer_pos is not None and offer_pos <= 3,
        "cited_urls": urls,
        "cited_domains": domains,
        "offer_cited": any(_domain_matches(d, odom) for d in domains),
        "sentiment": None,
        "sentiment_label": None,
        "offer_facts": [],
        "comparison": None,
        "judged_by": "none",
        "ok": bool(answer.get("ok", True)) and bool(text),
        "lang": cands.lang,
        "name_mentions": _name_mentions(text, skip_spans),
        "identity": identity,
        "identity_evidence": id_evidence or (_lookalike_evidence(text, offer) if identity == "lookalike_only"
                                             else None),
        "lookalike_mentioned": bool(la_named),
    }


def _lookalike_evidence(text, offer):
    sp = find_lookalikes(text, offer)
    if not sp:
        return None
    s = sp[0][0]
    ls = text.rfind("\n", 0, s) + 1
    le = text.find("\n", s)
    return _snippet(text[ls:(len(text) if le < 0 else le)], 240)


def _name_mentions(text, skip_spans, cap=300):
    """Capitalised name-like spans [text, offset] outside the sources section. entities.apply promotes
    those that match a known entity (named as a brand in another answer) to brands of this answer."""
    masked = mask_urls(text)
    out, seen = [], set()
    for m in NAME_ONLY_RE.finditer(masked):
        if any(a <= m.start() < b for a, b in skip_spans):
            continue
        t = re.sub(r"['’]s$", "", m.group(0))
        key = (t, m.start())
        if t and key not in seen:
            seen.add(key)
            out.append([t, m.start()])
            if len(out) >= cap:
                break
    return out


def _structure_style(lines):
    c = {"numbered": 0, "bulleted": 0, "headings": 0, "table": 0}
    for _, raw in lines:
        st = raw.strip()
        if st.startswith("|"):
            c["table"] += 1
        elif HEADING_RE.match(st):
            c["headings"] += 1
        elif NUMBERED_RE.match(st):
            c["numbered"] += 1
        elif BULLET_RE.match(st):
            c["bulleted"] += 1
    for k in ("table", "numbered", "bulleted", "headings"):
        if c[k] >= 2:
            return k
    return "prose"


def _entity_alias_map(entities):
    if not entities:
        return {}
    ents = entities.get("entities", entities) if isinstance(entities, dict) else entities
    m = {}
    for e in ents or []:
        for a in [e.get("name")] + list(e.get("aliases") or []):
            if a:
                m.setdefault(norm_key(a), e.get("id"))
    return m


def parse_all(answers, offer, entities=None):
    return [parse_answer(a, offer, entities) for a in answers]
