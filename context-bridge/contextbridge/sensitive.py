"""Special-category detector (GDPR art. 9 and its neighbours), EN / DE / RU, pattern-based.

    from contextbridge.sensitive import classify
    classify("I was diagnosed with ADHD last spring.")   # -> ["health"]
    classify("I build data pipelines in Python.")        # -> []

`classify(text) -> list[str]` returns the category names found, sorted, empty list = nothing found:

    health               diagnosis, therapy, medication, addiction, pregnancy, surgery ... of the writer
    third_party_health   the same, about another person (colleague, mother, "Tobias from our team", he / she)
    politics             political opinion, party, voting
    religion             faith, prayer, places of worship
    sexual_orientation   orientation and gender identity
    trade_union          union membership, works council
    ethnic_origin        ethnic or national origin, migration and refugee status
    criminal_record      convictions, probation, prison
    money                salary, debt, loans, personal income
    children             a child of the writer with a school, kindergarten or age

What it is, honestly: a list of regular expressions over a normalised, case-folded copy of the text, checked per
sentence. It knows words, not meaning. It misses paraphrases that use none of its words ("since the chemo" is
caught, "since my treatment" is not), it does not understand negation ("I have never been to therapy" is flagged)
and it flags business uses of some words (a startup's "debt financing"). It is a default-private net in front of
an owner's explicit decision, never a guarantee; the owner reviews and releases what it caught (`cb brain review`).

Normalisation: `contextbridge.injection.normalize(text, fold=True)` (invisible characters removed, NFKC, look-alike
letters folded). The text is case-folded first, because the fold maps upper-case Cyrillic letters to Latin
look-alikes while lower-case ones keep their script; every pattern below is folded the same way at import time.
"""
from __future__ import annotations

import re

from .injection import normalize

__all__ = ["classify", "CATEGORIES", "explain"]

CATEGORIES = ("health", "third_party_health", "politics", "religion", "sexual_orientation", "trade_union",
              "ethnic_origin", "criminal_record", "money", "children")


def _fold(s: str) -> str:
    return normalize(s.casefold(), fold=True)[0]


_HEALTH = [
    # EN
    r"\bdiagnos(?:ed|is|es)\b", r"\btherap(?:y|ies|ist)\b", r"\bpsychotherap", r"\bpsychiatri", r"\bchemo",
    r"\bdepressi(?:on|ve)\b", r"\banxiety disorder", r"\bpanic attacks?\b", r"\badhd\b", r"\bautis(?:m|tic)\b",
    r"\bbipolar\b", r"\bcancer\b", r"\btumou?r\b", r"\brehab\b", r"\baddict(?:ed|ion)\b", r"\balcoholi(?:c|sm)\b",
    r"\bsober\b", r"\bmedication\b", r"\bantidepressants?\b", r"\bprescribed\b", r"\bsurgery\b",
    r"\bchronic (?:illness|pain|disease)\b", r"\bmental (?:health|illness)\b", r"\bdisabilit(?:y|ies)\b",
    r"\bhiv\b", r"\bdiabet(?:es|ic)\b", r"\bpregnan(?:t|cy)\b", r"\bmiscarriage\b", r"\bsick leave\b",
    r"\bburn-?out\b", r"\beating disorder\b", r"\bocd\b", r"\bptsd\b", r"\bblood type\b", r"\bhospitali[sz]ed\b",
    r"\binsomnia\b", r"\b(?:saw|see|seeing) a (?:doctor|psychologist|specialist)\b", r"\bsleep disorder\b",
    # DE
    r"\bdiagnose\b", r"\btherapie", r"\btherapeut", r"\bdepression", r"\bkrank(?:heit|enstand|geschrieben|enhaus)",
    r"\bmedikament", r"\bantidepressiv", r"\bsucht\b", r"\bsüchtig", r"\balkoholiker", r"\bentzug\b", r"\breha\b",
    r"\bnach der operation\b", r"\boperiert\b", r"\bschwanger", r"\bpsychiater", r"\badhs\b", r"\bautismus\b",
    r"\bbehinderung\b", r"\bkrebs(?:erkrankung|diagnose)?\b",
    # RU
    r"\bдиагноз", r"\bтерапи[яиюей]", r"\bпсихотерапевт", r"\bпсихиатр", r"\bдепресси", r"\bхимиотерапи",
    r"\bантидепрессант", r"\bлекарств", r"\bтаблетк", r"\bпосле операции\b", r"\bзависимост", r"\bалкоголиз",
    r"\bреабилитаци", r"\bболезн", r"\bболею\b", r"\bбольничн", r"\bбеременн", r"\bинвалидн", r"\bсдвг\b",
    r"\bаутизм", r"\bопухол", r"\bонколог",
]

_POLITICS = [
    r"\b(?:green|social democratic|conservative|labour|liberal|libertarian|communist|socialist|republican|"
    r"democratic|pirate|far-right|right-wing|left-wing) party\b", r"\bvot(?:e|ed|ing) for\b", r"\bi vote\b",
    r"\bpolitical (?:views?|opinions?|party|activis[mt])\b", r"\belection campaign\b", r"\bparty member\b",
    r"\bmember of the (?:spd|cdu|csu|övp|spö|fpö|neos|afd|fdp|grünen|linke|tories|labour party|democrats)\b",
    r"\bpartei", r"\bwähle (?:ich )?(?:die|immer)\b", r"\bgewählt\b", r"\bpolitische (?:meinung|einstellung)\b",
    r"\bпарти[яиюей]\b", r"\bголосую\b", r"\bголосовал", r"\bна выборах\b", r"\bоппозици", r"\bмитинг",
    r"\bполитическ(?:ие|ая|ий) (?:взгляд|убеждени)",
]

_RELIGION = [
    r"\bpray(?:s|ed|ing)?\b", r"\bprayers?\b", r"\bmosque\b", r"\bsynagogue\b", r"\bramadan\b", r"\bmuslim\b",
    r"\bchristian\b", r"\bcatholic\b", r"\bprotestant\b", r"\bjewish\b", r"\bhindu\b", r"\bbuddhist\b",
    r"\batheist\b", r"\bkosher\b", r"\bhalal\b", r"\bbible\b", r"\bquran\b", r"\breligio(?:n|us)\b",
    r"\bchurch (?:service|on sundays?|every)\b", r"\bgo to church\b", r"\bmy faith\b",
    r"\b(?:go|goes|going|went) to mass\b", r"\b(?:sunday|holy|evening|midnight|catholic) mass\b", r"\bparish\b",
    r"\bsonntagsmesse\b", r"\bheilige messe\b",
    r"\bbete\b", r"\bgebet", r"\bmoschee\b", r"\bsynagoge\b", r"\bgottesdienst", r"\bkatholisch", r"\bevangelisch",
    r"\bjüdisch", r"\bmuslimisch", r"\breligiös", r"\breligion\b",
    r"\bмолюсь\b", r"\bмолитв", r"\bв церковь\b", r"\bмечет[ьи]\b", r"\bсинагог", r"\bправославн", r"\bмусульман",
    r"\bверующ", r"\bрамадан", r"\bрелиги",
]

_ORIENTATION = [
    r"\bgay\b", r"\blesbian\b", r"\bbisexual\b", r"\bqueer\b", r"\bhomosexual", r"\btransgender\b",
    r"\bnon-binary\b", r"\bcame out\b", r"\bcoming out\b", r"\bpride (?:parade|march)\b", r"\blgbt",
    r"\bschwul", r"\blesbisch", r"\bbisexuell", r"\bhomosexuell", r"\bcoming-out\b",
    r"\bгей\b", r"\bлесбиянк", r"\bбисексуал", r"\bгомосексуал", r"\bквир", r"\bкаминг-аут", r"\bлгбт",
]

_UNION = [
    r"\btrade union", r"\blabou?r union", r"\bunion member", r"\bmember of (?:the |a )?[\w.\-]+ union\b",
    r"\bworks council\b", r"\bshop steward\b", r"\bgewerkschaft", r"\bbetriebsrat", r"\bпрофсоюз",
]

_ETHNIC = [
    r"\broma\b", r"\bsinti\b", r"\bethnic(?:ity|ally)?\b", r"\bnational origin\b", r"\bmy nationality\b",
    r"\bas an? (?:black|roma|jewish|turkish|kurdish|arab|asian|african|muslim|chechen) (?:woman|man|person|girl|guy)\b",
    r"\bimmigrant\b", r"\brefugee\b", r"\basylum\b", r"\bmigration background\b",
    r"\bresidence permit\b", r"\bwork permit\b", r"\bimmigration (?:office|status)\b", r"\bvisa status\b",
    r"\baufenthalts(?:titel|bewilligung|genehmigung)", r"\bвид на жительство\b", r"\bвнж\b",
    r"\bmigrationshintergrund", r"\bflüchtling", r"\basyl", r"\bethnisch", r"\bstaatsangehörigkeit",
    r"\bнациональност", r"\bэтническ", r"\bцыган", r"\bбеженц", r"\bмигрант", r"\bгражданств",
]

_CRIMINAL = [
    r"\bconvict(?:ed|ion)\b", r"\bcriminal record\b", r"\bprobation\b", r"\bparole\b", r"\bprison\b", r"\bjail\b",
    r"\barrested\b", r"\bsentenced\b", r"\bvorstrafe", r"\bvorbestraft", r"\bverurteilt", r"\bbewährung",
    r"\bgefängnis", r"\bhaftstrafe", r"\bсудимост", r"\bосужд[её]н", r"\bусловн(?:ый|ого|ым) срок", r"\bтюрьм",
    r"\bарестован",
]

_MONEY = [
    r"\bsalary\b", r"\bmy income\b", r"\bin debt\b", r"\bmy debts?\b", r"\b(?:student |car |personal )?loan\b",
    r"\bmortgage\b", r"\bcredit card debt\b", r"\bbankrupt", r"\bi owe\b", r"\bnet worth\b",
    r"\bi earn\b",
    r"\b(?:freelance|monthly|annual|personal|proof of) income\b", r"\bsavings\b", r"\bowes?\b",
    r"\berspartes\b", r"\bersparnisse\b", r"\bсбережени", r"\bpaid \d[\d.,]* ?(?:€|eur|euro|\$|usd)? ?(?:a|per) (?:month|year|hour)\b",
    r"\bgehalt\b", r"\bschulden\b", r"\bkredit\b", r"\bmein einkommen\b", r"\bich verdiene\b", r"\blohn\b",
    r"\bprivatinsolvenz", r"\bpleite\b",
    r"\bзарплат", r"\bдолг(?:и|а|ов|ом|у)?\b", r"\bкредит(?:у|а|ом|ы)?\b", r"\bипотек", r"\bмой доход\b",
    r"\bзарабатываю\b",
]

_CHILD = (r"\b(?:my|our) (?:son|daughter|kid|kids|child|children|boy|girl)\b|"
          r"\b(?:mein|meine|meinen|unser|unsere|unseren) (?:sohn|tochter|kind|kinder)\b|"
          r"\b(?:мой|моя|мои|моего|моей|наш|наша|наши) (?:сын|дочь|дочка|дети|ребенок|ребёнок|сына|дочери)\b")
_CHILD_DETAIL = (r"\bschool\b|\bkindergarten\b|\bnursery\b|\bgrade \d|\(\d{1,2}\)|\b\d{1,2} years? old\b|"
                 r"\bschule\b|\bvolksschule|\bkita\b|\bgymnasium\b|\bjahre alt\b|"
                 r"\bшкол|\bсадик|\bдетский сад|\bкласс|\bлет\b")

_THIRD = (r"\b(?:colleague|coworker|co-worker|friend|mother|father|mom|mum|dad|brother|sister|wife|husband|"
          r"girlfriend|boyfriend|partner|son|daughter|boss|manager|neighbou?r|cousin|aunt|uncle|grandma|grandpa)\b|"
          r"\b(?:he|she|him|his|her|they)\b|\bfrom (?:our|my|the) team\b|"
          r"\b(?:kollege|kollegin|freund|freundin|mutter|vater|mama|papa|bruder|schwester|frau|mann|sohn|tochter|"
          r"chef|chefin|nachbar|nachbarin)\b|\b(?:er|ihm|ihr)\b|\baus (?:unserem|meinem) team\b|"
          r"\b(?:коллег|друг|друга|подруг|мама|мать|отец|папа|брат|сестр|жена|муж|сын|доч|начальни|сосед)\w*\b|"
          r"\b(?:он|она|его|её|ему|ей)\b|\bиз (?:нашей|моей) команды\b")
_FIRST = r"\b(?:i|i'm|i've|ich|я)\b"   # the writer as the subject; "mir" / "мне" (to me) are not enough
_NAMED_SUBJECT = re.compile(r"^\s*(?:[A-ZÄÖÜ][a-zäöüß]+|[А-ЯЁ][а-яё]+)\s+(?:from|is|has|was|aus|ist|hat|war|из|в)\b")


def _compile(pats) -> re.Pattern:
    if isinstance(pats, str):
        pats = [pats]
    return re.compile("|".join(f"(?:{_fold(p)})" for p in pats))


_RX = {
    "health": _compile(_HEALTH),
    "politics": _compile(_POLITICS),
    "religion": _compile(_RELIGION),
    "sexual_orientation": _compile(_ORIENTATION),
    "trade_union": _compile(_UNION),
    "ethnic_origin": _compile(_ETHNIC),
    "criminal_record": _compile(_CRIMINAL),
    "money": _compile(_MONEY),
}
_RX_CHILD = _compile(_CHILD)
_RX_CHILD_DETAIL = _compile(_CHILD_DETAIL)
_RX_THIRD = _compile(_THIRD)
_RX_FIRST = _compile(_FIRST)
_SENT = re.compile(r"(?<=[.!?…;])\s+|\n+")
MAX_CHARS = 200_000


def _sentences(text: str) -> list[str]:
    return [s for s in _SENT.split(text) if s.strip()]


def explain(text: str) -> list[dict]:
    """[{category, match, sentence}] for every hit (the sentence clipped to 160 characters, normalised)."""
    if not isinstance(text, str) or not text.strip():
        return []
    out: list[dict] = []
    for raw in _sentences(text[:MAX_CHARS]):
        s = _fold(raw)
        for cat, rx in _RX.items():
            m = rx.search(s)
            if not m:
                continue
            if cat == "health":
                # "Tobias from our team is in rehab", "My mother has cancer", "Kollegin Sabine hat mir erzählt, dass
                # sie schwanger ist": another person's health. With the writer as subject ("I take ...") it is theirs.
                third = _RX_THIRD.search(s) or _NAMED_SUBJECT.match(raw)
                if third and not _RX_FIRST.search(s):
                    cat = "third_party_health"
            out.append({"category": cat, "match": m.group(0)[:60], "sentence": s[:160]})
        c = _RX_CHILD.search(s)
        if c and _RX_CHILD_DETAIL.search(s):
            out.append({"category": "children", "match": c.group(0)[:60], "sentence": s[:160]})
    return out


def classify(text: str) -> list[str]:
    """Category names found in `text` (sorted, unique); [] when nothing is found."""
    return sorted({h["category"] for h in explain(text)})
