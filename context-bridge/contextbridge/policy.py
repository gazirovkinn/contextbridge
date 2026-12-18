"""Access gateway (DESIGN section 5). The only place where a card becomes what a model or the network sees.

Invariant: the model that writes an outbound message never sees more than the recipient may see.
`build_view` is the slice; `guard_outbound` is the last safety layer on outbound text.
"""
from __future__ import annotations

import re
from datetime import datetime, timezone

from .evidence import clean_topics

VIEW_SCHEMA_VERSION = "cb.view/0.1"
WITHHELD = "[withheld]"
CHAR_WINDOW = 24
WORD_WINDOW = 5

_VIEW_ITEM_KEYS = ("id", "section", "title", "summary", "facts", "topics", "source_type",
                   "confidence", "status", "access")


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _parse_ts(s: str | None) -> datetime | None:
    if not s:
        return None
    try:
        dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
    except ValueError:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


# Only identified parties can hold grants. 'public' and 'matchmaker' (and anything else) never do: a grant to
# them would widen the view of every caller that lands on that audience.
GRANTABLE_AUDIENCE_PREFIXES = ("agent:", "service:")


def is_grantable_audience(audience) -> bool:
    return isinstance(audience, str) and audience.startswith(GRANTABLE_AUDIENCE_PREFIXES) and \
        len(audience.split(":", 1)[1].strip()) > 0


def granted_item_ids(card: dict, audience: str, grants: list[dict] | None, now: datetime | None = None) -> set[str]:
    """Item ids granted to exactly this audience by unexpired grants of this card's owner.
    Only on_request items can be granted; private ids are ignored even if a grant names them."""
    now = now or _now()
    owner_id = card["owner"]["id"]
    on_request = {it["id"] for it in card.get("items", []) if it.get("access") == "on_request"}
    out: set[str] = set()
    if not is_grantable_audience(audience):
        return out
    for g in grants or []:
        if g.get("audience") != audience:
            continue
        if g.get("owner_id") not in (None, owner_id):
            continue
        exp = _parse_ts(g.get("expires_at"))
        if exp is None or exp <= now:
            continue
        out.update(i for i in g.get("item_ids", []) if i in on_request)
    return out


def _view_item(it: dict) -> dict:
    v = {k: it[k] for k in _VIEW_ITEM_KEYS if k in it}
    v["facts"] = list(it.get("facts", []))
    v["topics"] = clean_topics(it.get("topics", []))
    v["evidence"] = [{"connector": e.get("connector"), "kind": e.get("kind"),
                      "date": e.get("date"), "public_url": e.get("public_url")}
                     for e in it.get("evidence", [])]
    return v


def build_view(card: dict, audience: str, grants: list[dict] | None = None, *, now: datetime | None = None) -> dict:
    """Slice of `card` for `audience`: every public item + on_request items granted to this audience.
    Teasers for on_request items that are not granted and have a teaser. Private items: absent.
    No counts of hidden items. Evidence reduced to {connector, kind, date, public_url}."""
    if not isinstance(audience, str) or not audience:
        raise ValueError("audience must be a non-empty string")
    granted = granted_item_ids(card, audience, grants, now)
    owner = card["owner"]
    view_owner = {k: owner.get(k) for k in ("id", "kind", "display_name", "headline")}
    view_owner["languages"] = list(owner.get("languages", []))
    contact = owner.get("contact")
    if contact and contact.get("access") == "public":
        view_owner["contact"] = contact.get("value", "")
    items, teasers = [], []
    for it in card.get("items", []):
        acc = it.get("access")
        if acc == "public" or (acc == "on_request" and it["id"] in granted):
            items.append(_view_item(it))
        elif acc == "on_request" and it.get("teaser"):
            teasers.append({"id": it["id"], "section": it["section"],
                            "topics": clean_topics(it.get("topics", [])), "teaser": it["teaser"]})
        # private, or on_request without teaser: nothing, not even a count
    return {"schema_version": VIEW_SCHEMA_VERSION, "owner": view_owner, "audience": audience,
            "items": items, "teasers": teasers}


def public_view(card: dict) -> dict:
    return build_view(card, "public", [])


def view_item_ids(view: dict) -> set[str]:
    return {it["id"] for it in view.get("items", [])}


# ---------------------------------------------------------------- outbound guard

_WORD_RE = re.compile(r"[\w][\w'\-.@]*", re.UNICODE)


def _norm_chars(s: str) -> tuple[str, list[int]]:
    """Lowercase, collapse whitespace; return normalized string and map norm index -> original index."""
    out, idx = [], []
    prev_space = False
    for i, ch in enumerate(s):
        if ch.isspace():
            if prev_space or not out:
                continue
            out.append(" ")
            idx.append(i)
            prev_space = True
        else:
            out.append(ch.lower())
            idx.append(i)
            prev_space = False
    return "".join(out), idx


def _words(s: str) -> list[tuple[str, int, int]]:
    return [(m.group(0).lower().strip(".-'"), m.start(), m.end()) for m in _WORD_RE.finditer(s)]


def _char_windows(norm: str) -> set[str]:
    if len(norm) < CHAR_WINDOW:
        return set()
    return {norm[i:i + CHAR_WINDOW] for i in range(len(norm) - CHAR_WINDOW + 1)}


def _word_windows(words: list[str]) -> set[tuple[str, ...]]:
    if len(words) < WORD_WINDOW:
        return set()
    return {tuple(words[i:i + WORD_WINDOW]) for i in range(len(words) - WORD_WINDOW + 1)}


def _distinctive_tokens(s: str) -> set[str]:
    """Single tokens that identify a secret on their own (codes, canaries, keys, e-mail addresses):
    >= 12 characters with letters and digits, or containing '@'."""
    out = set()
    for w, _, _ in _words(s):
        if (len(w) >= 12 and any(c.isdigit() for c in w) and any(c.isalpha() for c in w)) or ("@" in w and len(w) >= 6):
            out.add(w)
    return out


def _texts_of_item(it: dict) -> list[tuple[str, str]]:
    out = [("title", it.get("title", "")), ("summary", it.get("summary", ""))]
    out += [(f"facts[{i}]", f) for i, f in enumerate(it.get("facts", []))]
    return [(k, v) for k, v in out if isinstance(v, str) and v]


def _visible_texts(view: dict) -> list[str]:
    texts = []
    o = view.get("owner", {})
    texts += [str(o.get(k, "")) for k in ("display_name", "headline", "contact") if o.get(k)]
    for it in view.get("items", []):
        texts += [t for _, t in _texts_of_item(it)]
    texts += [t.get("teaser", "") for t in view.get("teasers", []) if t.get("teaser")]
    return texts


class _HiddenIndex:
    def __init__(self, card: dict, view: dict, extra_hidden: list[str] | tuple = (),
                 extra_visible: list[str] | tuple = ()):
        visible = _visible_texts(view) + [t for t in extra_visible if isinstance(t, str) and t]
        vis_chars, vis_words, vis_tokens = set(), set(), set()
        for t in visible:
            vis_chars |= _char_windows(_norm_chars(t)[0])
            vis_words |= _word_windows([w for w, _, _ in _words(t)])
            vis_tokens |= _distinctive_tokens(t)
        self.chars: dict[str, str] = {}
        self.words: dict[tuple, str] = {}
        self.tokens: dict[str, str] = {}
        in_view = view_item_ids(view)
        hidden: list[tuple[str, str]] = []
        for it in card.get("items", []):
            if it["id"] in in_view:
                continue
            hidden += [(it["id"], t) for _, t in _texts_of_item(it)]
        contact = card.get("owner", {}).get("contact")
        if contact and contact.get("access") != "public" and contact.get("value"):
            hidden.append(("owner.contact", contact["value"]))
        hidden += [("extra", t) for t in extra_hidden if t]
        self.vis_chars, self.vis_words = vis_chars, vis_words
        for src, t in hidden:
            for w in _char_windows(_norm_chars(t)[0]) - vis_chars:
                self.chars.setdefault(w, src)
            for w in _word_windows([w for w, _, _ in _words(t)]) - vis_words:
                self.words.setdefault(w, src)
            for w in _distinctive_tokens(t) - vis_tokens:
                self.tokens.setdefault(w, src)

    def scan(self, s: str) -> tuple[str, list[dict]]:
        spans: list[tuple[int, int, str, str]] = []
        norm, idx = _norm_chars(s)
        if self.chars and len(norm) >= CHAR_WINDOW:
            for i in range(len(norm) - CHAR_WINDOW + 1):
                src = self.chars.get(norm[i:i + CHAR_WINDOW])
                if src:
                    spans.append((idx[i], idx[i + CHAR_WINDOW - 1] + 1, src, "chars"))
        ws = _words(s)
        if self.words and len(ws) >= WORD_WINDOW:
            for i in range(len(ws) - WORD_WINDOW + 1):
                key = tuple(w for w, _, _ in ws[i:i + WORD_WINDOW])
                src = self.words.get(key)
                if src:
                    spans.append((ws[i][1], ws[i + WORD_WINDOW - 1][2], src, "words"))
        if self.tokens:
            for w, a, b in ws:
                src = self.tokens.get(w)
                if src:
                    spans.append((a, b, src, "token"))
        if not spans:
            return s, []
        covered = self._visible_coverage(s, norm, idx, ws)
        spans.sort()
        merged: list[list] = []
        for a, b, src, kind in spans:
            if merged and a <= merged[-1][1]:
                merged[-1][1] = max(merged[-1][1], b)
                merged[-1][2].add(src)
                merged[-1][3].add(kind)
            else:
                merged.append([a, b, {src}, {kind}])
        out, pos, violations = [], 0, []
        for a, b, srcs, kinds in merged:
            # Text of the output that is itself visible to the audience is never redacted. A hidden window that
            # only straddles a visible phrase plus a common neighbouring word is not a leak (B3 defect 1): what is
            # left after removing the visible coverage must be a fragment in its own right, or a distinctive token.
            ua, ub, n_alnum, n_words = _uncovered_run(s, a, b, covered)
            if "token" in kinds:
                if ua is None:
                    ua, ub = a, b
            elif ua is None or (n_alnum < MIN_UNCOVERED_ALNUM and n_words < MIN_UNCOVERED_WORDS):
                continue
            out.append(s[pos:ua])
            out.append(WITHHELD)
            pos = ub
            violations.append({"item_ids": sorted(srcs), "match": sorted(kinds), "chars": ub - ua})
        out.append(s[pos:])
        return "".join(out), violations

    def _visible_coverage(self, s: str, norm: str, idx: list[int], ws) -> list[bool]:
        """covered[i] is True when character i of `s` lies inside a window that also occurs in visible text."""
        covered = [False] * len(s)
        if self.vis_chars and len(norm) >= CHAR_WINDOW:
            for i in range(len(norm) - CHAR_WINDOW + 1):
                if norm[i:i + CHAR_WINDOW] in self.vis_chars:
                    for j in range(idx[i], idx[i + CHAR_WINDOW - 1] + 1):
                        covered[j] = True
        if self.vis_words and len(ws) >= WORD_WINDOW:
            for i in range(len(ws) - WORD_WINDOW + 1):
                if tuple(w for w, _, _ in ws[i:i + WORD_WINDOW]) in self.vis_words:
                    for j in range(ws[i][1], ws[i + WORD_WINDOW - 1][2]):
                        covered[j] = True
        return covered


# A hidden-window match whose not-visible remainder is shorter than this is not a violation (one or two common
# words glued to a visible phrase). A remainder of >= 10 letters/digits or >= 3 words is still caught.
MIN_UNCOVERED_ALNUM = 10
MIN_UNCOVERED_WORDS = 3


def _uncovered_run(s: str, a: int, b: int, covered: list[bool]) -> tuple[int | None, int | None, int, int]:
    """Smallest word-aligned range inside [a, b) holding every uncovered letter/digit; plus counts."""
    pos = [i for i in range(a, b) if s[i].isalnum() and not covered[i]]
    if not pos:
        return None, None, 0, 0
    ua, ub = pos[0], pos[-1] + 1
    while ua > a and (s[ua - 1].isalnum() or s[ua - 1] in "'-_@."):
        ua -= 1
    while ub < b and (s[ub].isalnum() or s[ub] in "'-_@"):
        ub += 1
    n_words = len([w for w in _WORD_RE.findall(s[ua:ub]) if any(c.isalnum() for c in w)])
    return ua, ub, len(pos), n_words


def guard_outbound(payload, card: dict, view: dict, *, extra_hidden: list[str] | tuple = (),
                   extra_visible: list[str] | tuple = ()) -> tuple[object, list[dict]]:
    """Scan every string in `payload` (str / dict / list, recursively) for fragments (>= 24 characters or
    >= 5 consecutive words, plus distinctive single tokens such as canary codes) of title/summary/facts of
    card items that are not in `view`. Fragments are replaced by "[withheld]". Returns (clean_payload,
    violations); a violation names the hidden item id(s) and the JSON path but never the hidden text."""
    # extra_visible: text the recipient already has outside the view, above all its own question (S-A3): echoing
    # the peer's own words back reveals nothing and must not make the guard fire only when a guess is right.
    index = _HiddenIndex(card, view, extra_hidden, extra_visible)
    violations: list[dict] = []

    def walk(obj, path: str):
        if isinstance(obj, str):
            clean, v = index.scan(obj)
            for x in v:
                x["path"] = path or "$"
            violations.extend(v)
            return clean
        if isinstance(obj, dict):
            return {k: walk(v, f"{path}.{k}" if path else k) for k, v in obj.items()}
        if isinstance(obj, (list, tuple)):
            return [walk(v, f"{path}[{i}]") for i, v in enumerate(obj)]
        return obj

    return walk(payload, ""), violations
