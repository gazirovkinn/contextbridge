"""Text helpers of the brain: chunking, deterministic refs, the FTS5 query builder (EN / DE / RU)."""
from __future__ import annotations

import hashlib
import re

MAX_CHUNK_CHARS = 1200        # size bound of one chunk (characters)
MIN_CHUNK_CHARS = 20          # shorter fragments are merged into a neighbour or dropped

_WS = re.compile(r"\s+")


def norm_ws(s: str) -> str:
    return _WS.sub(" ", s or "").strip()


def make_ref(source: str, doc: str, locator: str, text: str, salt: int = 0) -> str:
    h = hashlib.sha256(f"{source}|{doc}|{locator}|{text}|{salt}".encode("utf-8")).hexdigest()[:8]
    return f"br:{source}:{h}"


REF_RE = re.compile(r"^br:([a-z0-9][a-z0-9-]{0,39}):([0-9a-f]{8})$")
SOURCE_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,39}$")


def safe_source_name(name: str) -> str:
    s = re.sub(r"[^a-z0-9-]+", "-", (name or "").lower()).strip("-")[:40]
    if not s or not SOURCE_RE.match(s):
        raise ValueError(f"invalid source name {name!r} (use a-z, 0-9 and '-')")
    return s


# ---------------------------------------------------------------- chunking

def _split_long(par: str, bound: int) -> list[str]:
    """Split one long paragraph at sentence ends, then at word boundaries, into pieces <= bound."""
    if len(par) <= bound:
        return [par]
    sents = re.split(r"(?<=[.!?…])\s+", par)
    out, cur = [], ""
    for s in sents:
        while len(s) > bound:                       # a single giant "sentence": cut at a space
            cut = s[:bound].rsplit(" ", 1)[0] or s[:bound]
            if cur:
                out.append(cur)
                cur = ""
            out.append(cut)
            s = s[len(cut):].lstrip()
        if cur and len(cur) + 1 + len(s) > bound:
            out.append(cur)
            cur = s
        else:
            cur = f"{cur} {s}".strip()
    if cur:
        out.append(cur)
    return out


def _pack(paras: list[tuple[int, str]], bound: int) -> list[tuple[int, str]]:
    """Merge consecutive paragraphs (line_no, text) into chunks <= bound; keep the first line number."""
    out: list[tuple[int, str]] = []
    cur_line, cur = None, ""
    for line, p in paras:
        for piece in _split_long(p, bound):
            if cur and len(cur) + 2 + len(piece) > bound:
                out.append((cur_line, cur))
                cur_line, cur = line, piece
            else:
                cur_line = cur_line if cur else line
                cur = f"{cur}\n\n{piece}" if cur else piece
    if cur:
        out.append((cur_line, cur))
    return out


def chunk_plain(text: str, bound: int = MAX_CHUNK_CHARS, first_line: int = 1) -> list[tuple[int, str]]:
    """Paragraph chunks of plain text: [(line_no, text)]."""
    paras: list[tuple[int, str]] = []
    buf: list[str] = []
    start = first_line
    for i, ln in enumerate((text or "").splitlines()):
        if ln.strip():
            if not buf:
                start = first_line + i
            buf.append(ln.rstrip())
        elif buf:
            paras.append((start, "\n".join(buf).strip()))
            buf = []
    if buf:
        paras.append((start, "\n".join(buf).strip()))
    return [(ln, t) for ln, t in _pack(paras, bound) if len(t.strip()) >= 1]


_HEADING = re.compile(r"^(#{1,6})\s+(.*\S)\s*$")
_FENCE = re.compile(r"^\s*(```|~~~)")


def chunk_markdown(body: str, first_line: int = 1, bound: int = MAX_CHUNK_CHARS) -> list[tuple[str, int, str]]:
    """Chunks of a markdown body on headings and paragraphs: [(heading_path, line_no, text)].
    The heading path is 'H2 / H3'; the H1 is the document title and not repeated. Fenced code stays one block."""
    sections: list[tuple[str, list[tuple[int, str]]]] = []
    stack: list[tuple[int, str]] = []
    cur_paras: list[tuple[int, str]] = []
    buf: list[str] = []
    buf_start = first_line
    in_fence = False

    def heading_path() -> str:
        return " / ".join(t for lvl, t in stack if lvl > 1)

    def flush_buf():
        nonlocal buf
        if buf:
            cur_paras.append((buf_start, "\n".join(buf).strip()))
            buf = []

    cur_heading = ""
    for i, ln in enumerate((body or "").splitlines()):
        line_no = first_line + i
        if _FENCE.match(ln):
            if not buf:
                buf_start = line_no
            buf.append(ln.rstrip())
            in_fence = not in_fence
            continue
        if in_fence:
            buf.append(ln.rstrip())
            continue
        m = _HEADING.match(ln)
        if m:
            flush_buf()
            if cur_paras:
                sections.append((cur_heading, cur_paras))
            cur_paras = []
            lvl = len(m.group(1))
            stack = [(l, t) for l, t in stack if l < lvl] + [(lvl, m.group(2).strip())]
            cur_heading = heading_path()
            continue
        if ln.strip():
            if not buf:
                buf_start = line_no
            buf.append(ln.rstrip())
        else:
            flush_buf()
    flush_buf()
    if cur_paras:
        sections.append((cur_heading, cur_paras))
    out: list[tuple[str, int, str]] = []
    for heading, paras in sections:
        for ln, t in _pack(paras, bound):
            out.append((heading, ln, t))
    return out


_WIKI = re.compile(r"\[\[([^\]|#]+)(?:#[^\]|]*)?(?:\|([^\]]+))?\]\]")


def wiki_links_to_text(s: str) -> str:
    """Obsidian [[Page]] -> Page, [[Page|alias]] -> alias (the link text is kept, the brackets go)."""
    return _WIKI.sub(lambda m: (m.group(2) or m.group(1)).strip(), s)


# ---------------------------------------------------------------- query builder

STOP = set("""
a an the and or of to in on for with is are was were be been being do does did done you your yours i me my mine we our
ours it its what which who whom how when where why can could would should will shall may might must have has had having
about from by at as this that these those there their them they he she his her any some all tell please also just than
then so if not no yes into out up down over more most very much many such only own same other each few both between
during before after above below again further once here s t don now know like want get got make made give gave let us
der die das den dem des ein eine einer eines einem einen und oder aber ist sind war waren sein bin bist hat haben hatte
ich du er sie es wir ihr mich dich mir dir uns euch sich mein dein unser was wer wie wo wann warum welche welcher
welches mit von zu zum zur im in am an auf aus bei nach über unter vor für ohne um durch gegen auch noch nur schon sehr
nicht kein keine kann können konnte soll sollte will wollen muss müssen dass wenn als ob so da hier dort bitte gibt
и в во не что он на я с со как а то все она так его но да ты к у же вы за бы по только ее мне было вот от меня еще нет
о из ему теперь когда даже ну вдруг ли если уже или ни быть был него до вас нибудь опять уж вам ведь там потом себя
ничего ей может они тут где есть надо ней для мы тебя их чем была сам чтоб без будто чего раз тоже себе под будет ж
тогда кто этот того потому этого какой совсем ним здесь этом один почти мой тем чтобы нее сейчас были куда зачем всех
никогда можно при наконец два об другой хоть после над больше тот через эти нас про всего них какая много разве три
эту моя впрочем хорошо свою этой перед иногда лучше чуть том нельзя такой им более всегда конечно всю между твой твои
ваш ваши расскажи скажи пожалуйста какие каких который которые
owner owners per
""".split())
# "owner": a room mediator says "your owner" for the person behind the agent; the word names nobody in the data.

# ---------------------------------------------------------------- question intents (F5)
# The questions a room mediator asks are interview-style ("what does your owner need / want next / which hours /
# how do they work"). Their own words rarely occur in the owner's data, so the query builder adds a few synonyms of
# the intent, and `Brain.ask` also retrieves the owner's interview answer to the matching interview question.
# (name, trigger regex on the question, extra query words, interview question ids). Order = priority.
INTENTS: list[tuple[str, re.Pattern, tuple[str, ...], tuple[str, ...]]] = [
    ("need", re.compile(r"\bneeds?\b|\blooking for\b|\bseeking\b|\brequire|\bwish(?:list)?\b|\bbrauch|\bsuch(?:t|en)\b"
                        r"|\bнуж|\bищет"),
     ("looking", "need", "needs", "seeking", "wishlist", "missing"), ("looking_for", "problems")),
    ("constraints", re.compile(r"\bconstraints?\b|\bhours?\b|\btime ?zone\b|\bavailab|\bschedule\b|\bdates?\b"
                               r"|\bzeit\b|\bstunden\b|\bвремя\b|\bчасов"),
     ("hours", "week", "evenings", "weekends", "available", "time", "languages"), ("time", "languages", "constraints")),
    ("style", re.compile(r"\blike to work\b|\bwork(?:s|ing)? (?:in a team|together|with others)\b|\bpace\b"
                         r"|\bcommunicat|\bdecisions?\b|\barbeite[nt]?\b.*\bteam\b"),
     ("pace", "decide", "decides", "decisions", "async", "remote", "plan", "check"), ("work_style", "people")),
    ("interest", re.compile(r"\bnext\b|\binterested\b|\btopics?\b|\bwants? to (?:work|build|learn|do)\b|\bplans?\b"
                            r"|\bnächste|\bдальше\b"),
     ("next", "plan", "plans", "learning", "ideas", "working"), ("working_on", "learning")),
    ("offer", re.compile(r"\bskills?\b|\bexperience\b|\bbring\b|\bstrongest\b|\bbest at\b|\bexpertise\b"
                         r"|\bcan (?:give|offer|help)\b|\bfähigkeit|\bopыт|\bопыт"),
     ("built", "shipped", "experience", "best", "help", "give"), ("best_at", "can_give", "built")),
]


def intents_of(question: str) -> list[str]:
    """Intent names of a question, in priority order ([] for anything else)."""
    q = (question or "").lower()
    return [name for name, rx, _, _ in INTENTS if rx.search(q)]


def intent_interview_ids(question: str) -> list[str]:
    """Interview question ids that answer the question's intents, in priority order, deduplicated."""
    names = set(intents_of(question))
    out: list[str] = []
    for name, _, _, ids in INTENTS:
        if name in names:
            out += [i for i in ids if i not in out]
    return out


# "Which skill is the WEAKEST" names the offer intent but asks the opposite: the owner's "best at" answer would be a
# wrong answer, so such questions are not routed (word search still runs). Seen in a real local room, F6.
_CONTRARY = re.compile(r"\bweak|\bworst\b|\bleast\b|\bnot good\b|\bschwäch|\bслаб|\bхуже")


def primary_interview_ids(question: str) -> list[str]:
    """Interview question ids of the question's FIRST intent only (F6). `Brain.ask` adds these answers to the
    retrieved set: "which skills does your owner NEED" also names skills, but the owner's answer to "what are you
    best at" does not answer it, so only the primary intent routes."""
    names = intents_of(question)
    if not names or _CONTRARY.search((question or "").lower()):
        return []
    return list(next(ids for name, _, _, ids in INTENTS if name == names[0]))


_TOKEN =re.compile(r"[^\W_]+(?:[-+#.][^\W_]+)*", re.UNICODE)


def query_terms(question: str, limit: int = 16) -> list[str]:
    """Content terms of a natural-language question, in order, deduplicated, lower case."""
    out: list[str] = []
    for t in _TOKEN.findall((question or "").lower()):
        for part in re.split(r"[-+#.]", t):
            if len(part) < 2 or part in STOP or part.isdigit() and len(part) < 4:
                continue
            if part not in out:
                out.append(part)
    return out[:limit]


def _q(term: str) -> str:
    return '"' + term.replace('"', "") + '"'


def fts_query(question: str) -> str | None:
    """FTS5 MATCH expression: the content-term phrase (preferred: it ranks highest because it also matches
    every single term) OR each term OR a prefix of long terms (crude stemming for EN/DE/RU inflection)."""
    terms = query_terms(question)
    if not terms:
        return None
    parts: list[str] = []
    if len(terms) > 1:
        parts.append(_q(" ".join(terms)))
    for t in terms:
        parts.append(_q(t))
        if len(t) >= 6:
            parts.append(_q(t[:max(4, len(t) - 2)]) + "*")
    names = set(intents_of(question))
    for name, _, extra, _ in INTENTS:       # intent synonyms: alternatives only, the question's own terms rank first
        if name in names:
            parts += [_q(w) for w in extra]
    return " OR ".join(dict.fromkeys(parts))


def first_sentences(text: str, n: int = 2, limit: int = 300) -> str:
    t = norm_ws(text)
    sents = re.split(r"(?<=[.!?…])\s+", t)
    out = " ".join(sents[:n]).strip()
    if len(out) > limit:
        out = out[:limit].rsplit(" ", 1)[0].rstrip(",;:-") + "…"
    return out
