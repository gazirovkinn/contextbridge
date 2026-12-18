"""Entity resolution: brand candidates across answers -> entities (DESIGN section 5, entities.json).

Rules (llm=None): normalised names (diacritics folded, legal forms and city words stripped, leading
article dropped), merge on equal key, equal compact key (no spaces) or alternative names given by the
parser; a conservative fuzzy merge only for long names (difflib ratio >= 0.92, both >= 8 characters).
SAII vs SAIC never merge (short names need an exact key). Type "direct" unless a hint says otherwise,
with "type_source" naming where the type came from.

With an llm callable (signature of geolab.llm.call_json) one batched call may merge aliases, drop
non-brands and set direct/indirect/other. Its output is validated; on any problem the rules stand.
"""
import copy
import difflib
import re

from . import parser as P

LEGAL = set("""gmbh ag inc llc ltd limited co kg og ev e.v eu corp corporation sa srl plc gbr ug mbh se bv
ооо зао оао ао ип""".split())
LEAD_ARTICLES = set("the die der das le la el".split())
TYPES = ("offer", "direct", "indirect", "source", "other", "lookalike")
LOOKALIKE_REASON = "declared by the client as a look-alike (offer.lookalikes): a different organisation, never the offer"


# One-word keys that name nothing (D2 13.12, GAPS row 2): a brand whose key is one of these is never an
# entity, and city words are only stripped when what is left is not one of these ("AI Austria" stays
# "ai austria", never "ai").
GENERIC_KEYS = set("""ai ki it tech technology data digital ort termine events event club clubs students student
studierende workshop workshops community meetup meetups hackathon news info kontakt contact team home about
online kurse kurs programm program thema eintritt einstieg format listing workflows learning lernen career
networking society group center centre academy uni university universitat hochschule""".split())


def canon(name):
    """Normalised key: folded tokens without legal forms, city words and a leading article.

    City and country words are stripped only if the rest is a specific name: "Impact Hub Vienna" -> "impact
    hub", but "AI Austria" -> "ai austria" (the rest, "ai", is a generic word) and "Vienna" -> "vienna"."""
    toks = re.findall(r"\w+", P.fold(name or ""))
    base = [t for t in toks if t not in LEGAL]
    core = [t for t in base if t not in P.CITY]
    while core and core[0] in LEAD_ARTICLES:
        core = core[1:]
    if not core or (len(core) < len(base) and len(core) == 1 and core[0] in GENERIC_KEYS):
        core = base
        while core and core[0] in LEAD_ARTICLES and len(core) > 1:
            core = core[1:]
    if not core:
        core = toks
    return " ".join(core)


def is_generic_key(key):
    """A key that must never identify an entity: one generic word (or a city word alone)."""
    toks = str(key or "").split()
    return len(toks) == 1 and (toks[0] in GENERIC_KEYS or toks[0] in P.CITY)


# Entity kind (D2 13.12, EXPERT_GEO findings 6 and 9): universities and other institutions are listed
# separately and never ranked among the offer's competitors. Rules on the folded name; a "kind" already set
# on the entity (model typing, manual) wins.
INSTITUTION_TOKENS = set("""university universitat universitaet universite uni hochschule fachhochschule fh
tu wu meduni boku ministry ministerium bundesministerium magistrat stadt city chamber kammer wko ams ffg aws
fwf oeh oh hochschulerschaft hochschuelerschaft hochschulerinnenschaft akademie academy institute institut school schule gymnasium
bibliothek library college""".split())
INSTITUTION_NAMES = {"wu", "tu wien", "tu", "wu wien", "uni wien", "universitat wien", "meduni wien", "boku",
                     "oh", "oh wu", "fh technikum wien", "fh campus wien", "wko", "ams", "ffg", "aws", "fwf",
                     "wirtschaftsuniversitat wien", "technische universitat wien", "stadt wien", "city of vienna"}


ORGANISATION_TOKENS = set("""club clubs society verein community group team association network initiative
hackathon meetup meetups startup lab""".split())


def entity_kind(e):
    """"institution" | "organisation" (default) | "offer". e: entity dict or a name."""
    if isinstance(e, str):
        e = {"name": e}
    e = e or {}
    if e.get("kind"):
        return e["kind"]
    if e.get("type") == "offer":
        return "offer"
    for nm in [e.get("name")]:  # the entity's own name only: merged aliases can be wrong (an event + "WU Campus")
        k = canon(nm)
        full = " ".join(re.findall(r"\w+", P.fold(nm or "")))
        if set(full.split()) & ORGANISATION_TOKENS:
            return "organisation"  # "TU Wien Robotics Club", "WU AI Society": a club at an institution
        if k in INSTITUTION_NAMES or full in INSTITUTION_NAMES:
            return "institution"
        toks = full.split()
        if toks and (toks[0] in INSTITUTION_TOKENS and toks[0] not in ("academy", "akademie", "institute", "institut",
                                                                       "school", "library", "college")):
            # "TU Wien", "WU Executive Academy", "Uni Wien", "FH Campus" (first word is the institution)
            return "institution"
        if any(t in ("university", "universitat", "universitaet", "hochschule", "fachhochschule", "ministerium",
                     "ministry", "magistrat", "hochschulerinnenschaft", "hochschulerschaft") for t in toks):
            return "institution"
    return "organisation"


def comparable(e, offer_kind="organisation"):
    """True if entity e can be a comparison target for an offer of offer_kind (same kind)."""
    return entity_kind(e) == offer_kind


def compact(key):
    return key.replace(" ", "")


class _UF:
    def __init__(self):
        self.p = {}

    def find(self, x):
        self.p.setdefault(x, x)
        while self.p[x] != x:
            self.p[x] = self.p[self.p[x]]
            x = self.p[x]
        return x

    def union(self, a, b):
        ra, rb = self.find(a), self.find(b)
        if ra != rb:
            # deterministic root: smaller key wins
            if rb < ra:
                ra, rb = rb, ra
            self.p[rb] = ra


def _fuzzy_same(a, b):
    ca, cb = compact(a), compact(b)
    if len(ca) < 8 or len(cb) < 8:
        return False
    return difflib.SequenceMatcher(None, ca, cb).ratio() >= 0.92


def build_entities(parsed_list, offer, llm=None, hints=None):
    """parsed_list -> {"entities": [...], "built_by": "rules|llm", "note": "", "dropped": [...]}.

    hints: optional {name: type} (e.g. {"Hauptbücherei Wien": "indirect"})."""
    offer = offer or {}
    hints = {canon(k): v for k, v in (hints or {}).items() if v in TYPES}
    uf = _UF()
    names = {}       # key -> {raw: count}
    first_seen = {}  # key -> (answer index, position)
    answers_of = {}  # key -> set(answer_id)
    urls = {}        # key -> {url: count}
    offer_keys = set()
    la_keys = {canon(n) for n in P.lookalike_names(offer)} - {""}
    for p in parsed_list or []:
        for b in p.get("brands", []):
            if b.get("is_lookalike") and canon(b.get("name_raw")):
                la_keys.add(canon(b.get("name_raw")))
    generic_dropped = {}
    for ai, p in enumerate(parsed_list or []):
        for b in p.get("brands", []):
            raw = b.get("name_raw") or ""
            k = canon(raw)
            if not k:
                continue
            if is_generic_key(k) and not b.get("is_offer") and k not in la_keys:
                generic_dropped[k] = generic_dropped.get(k, 0) + 1  # "Tech", "Ort", "AI": never an entity
                continue
            uf.find(k)
            names.setdefault(k, {})
            names[k][raw] = names[k].get(raw, 0) + 1
            first_seen.setdefault(k, (ai, b.get("position") or 0))
            answers_of.setdefault(k, set()).add(p.get("answer_id"))
            if b.get("url"):
                urls.setdefault(k, {})
                urls[k][b["url"]] = urls[k].get(b["url"], 0) + 1
            if b.get("is_offer") and k not in la_keys:
                offer_keys.add(k)
            for alt in b.get("alt_names") or []:
                ka = canon(alt)
                if ka and is_generic_key(ka):
                    continue
                if ka and (ka in la_keys) != (k in la_keys):
                    continue  # a declared look-alike is never joined with another name
                if ka and b.get("is_offer") and not P.matches_offer(alt, offer):
                    continue  # only names that match the offer's own terms join the offer
                if ka:
                    uf.union(k, ka)
                    names.setdefault(ka, {})
                    names[ka][alt] = names[ka].get(alt, 0)
                    first_seen.setdefault(ka, (ai, b.get("position") or 0))
                    answers_of.setdefault(ka, set())
    keys = sorted(names)
    by_compact = {}
    for k in keys:
        by_compact.setdefault(compact(k), []).append(k)
    for ks in by_compact.values():
        for k in ks[1:]:
            uf.union(ks[0], k)
    own_keys = {canon(x) for x in [offer.get("name")] + list(offer.get("aliases") or []) if x}
    long_keys = [k for k in keys if len(compact(k)) >= 8]
    for i, a in enumerate(long_keys):
        for b in long_keys[i + 1:]:
            if a in offer_keys or b in offer_keys or a in own_keys or b in own_keys or a in la_keys or b in la_keys:
                continue  # never fuzzy-merge into the offer: look-alikes stay separate (flagged instead)
            if uf.find(a) != uf.find(b) and _fuzzy_same(a, b):
                uf.union(a, b)
    # the offer: every key that matched the offer, plus its own name and aliases
    own = [offer.get("name")] + list(offer.get("aliases") or [])
    offer_root = None
    for k in sorted(offer_keys):
        offer_root = uf.find(k) if offer_root is None else offer_root
        uf.union(offer_root, k)
        offer_root = uf.find(offer_root)
    groups = {}
    for k in keys:
        groups.setdefault(uf.find(k), []).append(k)
    ents = []
    for root, ks in groups.items():
        raw_counts = {}
        for k in ks:
            for raw, c in names[k].items():
                raw_counts[raw] = raw_counts.get(raw, 0) + c
        name = sorted(raw_counts.items(), key=lambda x: (-x[1], len(x[0]), x[0]))[0][0]
        is_offer = offer_root is not None and uf.find(root) == uf.find(offer_root)
        n_ans = len(set().union(*[answers_of.get(k, set()) for k in ks]))
        url_counts = {}
        for k in ks:
            for u, c in urls.get(k, {}).items():
                url_counts[u] = url_counts.get(u, 0) + c
        url = sorted(url_counts.items(), key=lambda x: (-x[1], x[0]))[0][0] if url_counts else None
        hint = next((hints[k] for k in ks if k in hints), None)
        if is_offer:
            etype, tsrc = "offer", "offer"
        elif any(k in la_keys for k in ks):
            etype, tsrc = "lookalike", "declared"
        elif hint:
            etype, tsrc = hint, "hint"
        elif P.DOMAIN_TEXT_RE.match(name):
            etype, tsrc = "source", "rules"
        else:
            etype, tsrc = "direct", "rules"
        ents.append({"name": name, "aliases": sorted(raw_counts, key=lambda x: (-raw_counts[x], x)),
                     "type": etype, "type_source": tsrc, "url": url, "n_answers": n_ans,
                     "keys": sorted(ks), "_first": min(first_seen[k] for k in ks)})
    if not any(e["type"] == "offer" for e in ents):
        nm = offer.get("name") or offer.get("domain") or "offer"
        ents.append({"name": nm, "aliases": [], "type": "offer", "type_source": "offer",
                     "url": offer.get("final_url") or offer.get("url"), "n_answers": 0,
                     "keys": [canon(nm)], "_first": (-1, 0)})
    for e in ents:
        if e["type"] == "offer":
            for a in own:
                if a and a not in e["aliases"]:
                    e["aliases"].append(a)
                if a and canon(a) and canon(a) not in e["keys"]:
                    e["keys"].append(canon(a))
    ents.sort(key=lambda e: (e["type"] != "offer", -e["n_answers"], e["_first"], e["name"]))
    for i, e in enumerate(ents, 1):
        e["id"] = "e%d" % i
        del e["_first"]
    for e in ents:
        e["kind"] = entity_kind(e)
    out = {"entities": [_order(e) for e in ents], "built_by": "rules", "note": "",
           "dropped": [{"name": k, "keys": [k], "reason": "generic word, not a name (D2 13.12)", "count": c}
                       for k, c in sorted(generic_dropped.items())]}
    if llm is not None:
        out = _llm_refine(out, offer, llm)
    flag_lookalikes(out, offer)
    return out


# --------------------------------------------------------------------------- look-alikes of the offer

GENERIC_BUSINESS = set("""coworking cowork fitness studio studios space spaces club clubs society group center centre
academy school schools initiative association verein network hub lab labs gym community students student team
workspace workspaces office offices company services service institute""".split())


def _lev(a, b):
    if a == b:
        return 0
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb)))
        prev = cur
    return prev[-1]


def _initials(name):
    letters = []
    for t in re.findall(r"[^\W_]+", name or ""):
        if t.isupper() and len(t) <= 6:
            letters.extend(P.fold(t))
        else:
            letters.append(P.fold(t[0]))
    return letters


def lookalike_reason(name, keys, offer):
    """Why an entity name could be confused with the offer, or None."""
    offer = offer or {}
    own = [x for x in [offer.get("name")] + list(offer.get("aliases") or []) if x]
    dom = P.offer_domain(offer)
    if dom:
        own.append(dom.split(".")[0])
    ekeys = {compact(k) for k in (keys or []) if k} | {compact(canon(name))}
    etoks = set(re.findall(r"\w+", " ".join(keys or []) + " " + canon(name)))
    for o in own:
        ko = compact(canon(o))
        if not ko:
            continue
        for ke in ekeys:
            if not ke or ke == ko:
                continue
            if len(ko) <= 6 and _lev(ke, ko) <= 1:
                return "name differs from %r by one letter (%s vs %s)" % (o, ke, ko)
            if difflib.SequenceMatcher(None, ke, ko).ratio() >= 0.75 and min(len(ke), len(ko)) >= 3:
                return "name close to %r (similarity %.2f)" % (o, difflib.SequenceMatcher(None, ke, ko).ratio())
        dist = {t for t in re.findall(r"\w+", canon(o)) if len(t) >= 4 and t not in GENERIC_BUSINESS
                and t not in P.COMMON}
        shared = dist & etoks
        if shared:
            return "shares the distinctive word %s with %r" % (", ".join(sorted(shared)), o)
        letters = re.sub(r"[^A-Za-z]", "", o)
        if o.isupper() and 2 <= len(letters) <= 6 and len(re.findall(r"\w+", name or "")) >= 2:
            need = set(P.fold(letters))
            ini = _initials(name)
            if need <= set(ini):
                return "initials %s contain the letters of the acronym %r" % ("".join(ini).upper(), o)
    return None


def flag_lookalikes(ents, offer):
    """Set lookalike_of_offer (+ lookalike_reason) on every non-offer entity; ents["lookalikes"] lists them.
    Look-alikes are never merged into the offer."""
    looks = []
    for e in ents.get("entities", []):
        if e.get("type") == "offer":
            e["lookalike_of_offer"] = False
            continue
        if e.get("type") == "lookalike":
            e["lookalike_of_offer"] = True
            e["lookalike_reason"] = LOOKALIKE_REASON
            looks.append({"id": e["id"], "name": e["name"], "reason": LOOKALIKE_REASON, "declared": True})
            continue
        why = lookalike_reason(e.get("name"), e.get("keys"), offer)
        if why is None:
            for a in e.get("aliases") or []:
                why = lookalike_reason(a, [canon(a)], offer)
                if why:
                    break
        e["lookalike_of_offer"] = why is not None
        if why:
            e["lookalike_reason"] = why
            looks.append({"id": e["id"], "name": e["name"], "reason": why})
    ents["lookalikes"] = looks
    return ents


def _order(e):
    keys = ["id", "name", "aliases", "type", "type_source", "url", "n_answers", "keys"]
    out = {k: e.get(k) for k in keys}
    for k in ("kind", "kind_source", "lookalike_of_offer", "lookalike_reason"):
        if k in e:
            out[k] = e[k]
    return out


# --------------------------------------------------------------------------- LLM refinement

LLM_SCHEMA = ('{"entities":[{"id":"e2","keep":true,"type":"direct|indirect|other","kind":"organisation|institution",'
              '"merge_into":null}]}')
LLM_MAX = 120


def llm_prompt(entities, offer):
    o = offer or {}
    market = o.get("market_label") or ", ".join(str(v) for v in (o.get("market") or {}).values() if v)
    from . import safety  # P2: names come from engine answers: JSON data block
    items = []
    for e in entities["entities"]:
        if e["type"] == "offer":
            continue
        al = [a for a in e["aliases"] if a != e["name"]][:4]
        items.append({"id": e["id"], "name": e["name"], "aka": al, "n_answers": e["n_answers"]})
    off = {"name": o.get("name", ""), "domain": o.get("domain", ""), "category": o.get("category", ""), "market": market}
    return (
        "Names were extracted automatically from AI assistant answers to buyer questions.\n"
        "The offer being measured is in field offer (name, domain, category, market).\n"
        "For every item decide:\n"
        "- keep: true if it is a named organisation, brand, venue or product; false if it is not a name "
        "(a generic phrase, a criterion, a section title, a price, a person).\n"
        "- type: \"direct\" if it offers the same kind of thing as the offer; \"indirect\" if it is a different "
        "kind of solution for the same need (e.g. a library or cafe instead of a coworking space); \"other\" "
        "if it is not a competitor (media, aggregator, booking platform, city, institution without a comparable "
        "offer).\n"
        "- kind: \"institution\" for a university, school, public body, chamber or ministry; else \"organisation\".\n"
        "- merge_into: the id of another item that is the same organisation under a different name, else null.\n"
        "Do not include statements about individual people. Use only the ids given. The items (id, name, aka, "
        "n_answers) are in field items.\n" + safety.DATA_RULE + "\n\n"
        + safety.data_block("offer", off) + "\n\n" + safety.data_block("items", items[:LLM_MAX]) + "\n")


def validate_llm(result, entities):
    """Return (decisions {id: {...}}, errors [str]). Raises nothing."""
    errs = []
    ids = {e["id"] for e in entities["entities"] if e["type"] not in ("offer", "lookalike")}
    if isinstance(result, list):
        result = {"entities": result}
    if not isinstance(result, dict) or not isinstance(result.get("entities"), list):
        return {}, ["not an object with an entities list"]
    dec = {}
    for item in result["entities"]:
        if not isinstance(item, dict):
            errs.append("item is not an object")
            continue
        i = item.get("id")
        if i not in ids:
            errs.append("unknown id %r" % (i,))
            continue
        keep = item.get("keep", True)
        typ = item.get("type", "direct")
        mi = item.get("merge_into")
        if not isinstance(keep, bool):
            errs.append("%s: keep not boolean" % i)
            continue
        if typ not in ("direct", "indirect", "other", "source"):
            errs.append("%s: bad type %r" % (i, typ))
            continue
        if mi is not None and (mi not in ids or mi == i):
            errs.append("%s: bad merge_into %r" % (i, mi))
            mi = None
        kind = item.get("kind")
        dec[i] = {"keep": keep, "type": typ, "merge_into": mi,
                  "kind": kind if kind in ("organisation", "institution") else None}
    if result["entities"] and len(errs) > len(result["entities"]) / 2:
        return {}, errs + ["more than half of the items invalid"]
    return dec, errs


def _llm_refine(ents, offer, llm):
    try:
        res = llm("entities", llm_prompt(ents, offer), LLM_SCHEMA)
    except Exception as e:  # noqa: BLE001 - any failure falls back to rules
        ents["note"] = "llm failed (%s: %s); rules kept" % (type(e).__name__, str(e)[:120])
        return ents
    dec, errs = validate_llm(res, ents)
    if not dec:
        ents["note"] = "llm output invalid (%s); rules kept" % "; ".join(errs[:3])
        return ents
    by_id = {e["id"]: e for e in ents["entities"]}

    def target(i, seen=()):
        d = dec.get(i)
        if not d or not d["merge_into"] or i in seen:
            return i
        t = d["merge_into"]
        if t in dec and not dec[t]["keep"]:
            return i
        return target(t, seen + (i,))

    keep_list, dropped = [], []
    for e in ents["entities"]:
        i = e["id"]
        if e["type"] in ("offer", "lookalike") or i not in dec:
            continue
        t = target(i)
        if t != i and t in by_id:
            tgt = by_id[t]
            for a in e["aliases"]:
                if a not in tgt["aliases"]:
                    tgt["aliases"].append(a)
            tgt["keys"] = sorted(set(tgt["keys"]) | set(e["keys"]))
            tgt["n_answers"] = max(tgt["n_answers"], e["n_answers"])
            e["_merged"] = t
    for e in ents["entities"]:
        i = e["id"]
        if e.get("_merged"):
            continue
        d = dec.get(i)
        if e["type"] not in ("offer", "lookalike") and d is not None:
            if not d["keep"]:
                dropped.append({"name": e["name"], "id": i, "keys": e["keys"], "reason": "llm: not a brand"})
                continue
            e["type"], e["type_source"] = d["type"], "llm"
            if d.get("kind"):
                e["kind"], e["kind_source"] = d["kind"], "llm"
        keep_list.append(e)
    merged = [{"name": e["name"], "id": e["id"], "into": e["_merged"]} for e in ents["entities"] if e.get("_merged")]
    for e in keep_list:
        e.pop("_merged", None)
    ents["entities"] = [_order(e) for e in keep_list]
    ents["dropped"] = [d for d in ents.get("dropped") or [] if "generic word" in str(d.get("reason"))] + dropped
    ents["merged"] = merged
    ents["built_by"] = "llm"
    ents["note"] = ("llm: %d decisions, %d invalid items ignored" % (len(dec), len(errs))) if errs else ""
    return ents


# --------------------------------------------------------------------------- apply


def _key_map(entities):
    ents = entities.get("entities", entities) if isinstance(entities, dict) else (entities or [])
    m = {}
    for e in ents:
        for k in (e.get("keys") or []) + [canon(a) for a in (e.get("aliases") or [])] + [canon(e.get("name"))]:
            if k and (not is_generic_key(k) or e.get("type") in ("offer", "lookalike")):
                m.setdefault(k, e)
    dropped = set()
    if isinstance(entities, dict):
        for d in entities.get("dropped") or []:
            for k in d.get("keys") or [canon(d.get("name"))]:
                if k not in m:
                    dropped.add(k)
    return m, dropped


def apply(parsed_list, entities, offer):
    """Attach entity ids to brands, drop brands of dropped entities, and promote prose mentions of known
    entities (recorded by the parser in name_mentions) to brands. Positions are renumbered by order of
    first appearance. Returns a new list."""
    kmap, dropped = _key_map(entities)
    out = []
    for p in parsed_list or []:
        q = copy.deepcopy(p)
        brands = []
        have = set()
        for b in q.get("brands", []):
            k = canon(b.get("name_raw"))
            if k in dropped and not b.get("is_offer"):
                continue
            e = kmap.get(k)
            if e is None:
                for alt in b.get("alt_names") or []:
                    e = kmap.get(canon(alt))
                    if e:
                        break
            b["entity_id"] = e["id"] if e else b.get("entity_id")
            if e and e.get("type") == "offer" and not b.get("is_lookalike"):
                b["is_offer"] = True
            if e and e.get("type") == "lookalike":
                b["is_offer"] = False
                b["is_lookalike"] = True
            if b["entity_id"] in have:
                continue  # two names of one entity in one answer: keep the first
            if b["entity_id"]:
                have.add(b["entity_id"])
            brands.append(b)
        for text, off in q.get("name_mentions") or []:
            toks = text.split()
            spans = sorted(((i, j) for i in range(len(toks)) for j in range(i + 1, len(toks) + 1)),
                           key=lambda x: (-(x[1] - x[0]), x[0]))
            for i, j in spans:
                sub = " ".join(toks[i:j])
                e = kmap.get(canon(sub))
                if not e:
                    continue
                if e.get("type") != "offer" and e["id"] not in have:
                    have.add(e["id"])
                    nb = {"name_raw": sub, "entity_id": e["id"], "position": None,
                          "is_offer": False, "snippet": text, "url": None, "source": "known_entity",
                          "offset": off + max(0, text.find(sub)), "alt_names": []}
                    if e.get("type") == "lookalike":
                        nb["is_lookalike"] = True
                        nb["fused_with_offer"] = False
                    brands.append(nb)
                break
        ls = q.get("list_start")
        for b in brands:
            if b.get("source") == "known_entity" and ls is not None and b.get("offset") is not None \
                    and b["offset"] < ls and not b.get("is_offer"):
                b["intro"] = True  # a prose mention before the list ranks after the list items (parser 0.4)
        if all(b.get("offset") is not None for b in brands):
            brands.sort(key=lambda b: (bool(b.get("intro")), b["offset"], bool(b.get("is_lookalike")), b["name_raw"]))
        pos = 0
        for i, b in enumerate(brands):
            shared = (b.get("is_lookalike") and b.get("fused_with_offer") and i > 0 and brands[i - 1].get("is_offer")
                      and brands[i - 1].get("offset") == b.get("offset"))
            if not shared:
                pos += 1
            b["position"] = pos
        q["brands"] = brands
        q["n_brands"] = len(brands)
        pos = next((b["position"] for b in brands if b.get("is_offer")), None)
        q["offer_mentioned"] = pos is not None or q.get("offer_recognised") is False  # echoed, not ranked
        q["offer_position"] = pos
        q["offer_in_top3"] = pos is not None and pos <= 3
        if "identity" in q:
            la = bool(q.get("lookalike_mentioned")) or any(b.get("is_lookalike") for b in brands)
            q["lookalike_mentioned"] = la
            if q["offer_mentioned"] and q["identity"] in ("lookalike_only", "none"):
                q["identity"] = "clean"
            elif not q["offer_mentioned"] and q["identity"] == "clean":
                q["identity"] = "lookalike_only" if la else "none"
            elif not q["offer_mentioned"] and q["identity"] == "none" and la:
                q["identity"] = "lookalike_only"
        out.append(q)
    return out
