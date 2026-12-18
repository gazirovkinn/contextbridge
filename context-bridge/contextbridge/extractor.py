"""Extractors: Evidence[] -> card items without access labels (DESIGN section 4, NORMATIVE interface).

Item dicts returned by `extract`: {section, title, summary, facts, topics, evidence_ids}. The builder adds id,
source_type, confidence, status (card.py rules) and access/teaser (access_rules.py).

- `HeuristicExtractor`: deterministic, no model call. Same input -> byte-identical output.
- `LLMExtractor`: asks a ModelBackend to compress evidence into items; drops every item that cites unknown
  evidence ids or none at all.
"""
from __future__ import annotations

import json
import re
from collections import Counter, defaultdict
from typing import Protocol

from .access_rules import is_restricted
from .card import SECTIONS
from .connectors.base import Evidence
from .evidence import (REFERENCE_TOKEN, clip, load_taxonomy, normalize_topic, sentences, topic_by_label,
                       topic_counts, topic_label, word_count)

SUMMARY_MAX, SUMMARY_QUOTE_MAX, FACT_MAX, FACTS_MAX = 400, 120, 200, 5

LOOK_RX = re.compile(r"^(looking for|seeking|we need|we are looking|suche|gesucht)\b", re.I)
GIVE_RX = re.compile(r"^(can help with|can offer|we offer|i offer|biete|bieten|what (i|we) can (bring|offer))\b", re.I)
NOW_RX = re.compile(r"^(now|currently|aktuell|this month|board focus)\b", re.I)
_ACHIEVE_RX = re.compile(r"\b(i|we|ich|wir)\b.{0,60}\b(built|build|ran|run|wrote|write|measured|found|ported|added|"
                         r"rewrote|designed|design|tested|shipped|reviewed|use|used|tracked|baue|habe|teste|bringe)\b", re.I)
KIND_WEIGHT = {"built": 3, "wrote": 2, "asked": 1}


class Extractor(Protocol):
    name: str

    def extract(self, owner: dict, evidence: list[Evidence]) -> list[dict]: ...


# ---------------------------------------------------------------- helpers

def special_role(ev: Evidence) -> str | None:
    """looking_for / can_give / working_on for a note section whose heading says so."""
    heading = (ev.meta or {}).get("heading") or ""
    if LOOK_RX.match(heading):
        return "looking_for"
    if GIVE_RX.match(heading):
        return "can_give"
    if NOW_RX.match(heading):
        return "working_on"
    return None


def evidence_topics(ev: Evidence, tax_path: str | None = None) -> Counter:
    """Topics an evidence supports. Long texts need two mentions or a mention in the title/heading."""
    tax = load_taxonomy(tax_path)
    body = topic_counts(ev.text, tax_path)
    head = topic_counts(ev.title + " " + ((ev.meta or {}).get("heading") or ""), tax_path)
    short = word_count(ev.text) < 80 and ev.connector != "github"   # repo READMEs mention other tools in passing
    out: Counter = Counter()
    for slug, n in body.items():
        if n >= 2 or short or slug in head:
            out[slug] += n
    for slug, n in head.items():
        out[slug] += 2 * n
    meta = ev.meta or {}
    if ev.connector == "github" and not meta.get("profile"):
        lang = tax.get("github_languages", {}).get(meta.get("language") or "")
        if lang:
            out[lang] += 3
        for t in meta.get("topics") or []:
            s = tax.get("github_topics", {}).get(t, None) if t in tax.get("github_topics", {}) else normalize_topic(t, tax_path)
            if s:
                out[s] += 3
    if ev.connector == "memory_export":
        for t in meta.get("declared_topics") or []:
            s = normalize_topic(t, tax_path) or topic_by_label(t, tax_path)
            if s:
                out[s] += 1
    if ev.connector == "expertise_map":
        for label in [meta.get("skill")] + list(meta.get("skills") or []):
            s = topic_by_label(label, tax_path) if label else None
            if s:
                out[s] += 4
    return out


def score_sentence(s: str, tax_path: str | None = None, allow_refs: bool = True) -> float:
    sc = min(3.0, float(sum(topic_counts(s, tax_path).values())))
    if re.search(r"\d", s):
        sc += 1.5
    if allow_refs and REFERENCE_TOKEN.search(s):
        sc += 3.5                      # specific identifiers are what the owner looks for in his own card
    if _ACHIEVE_RX.search(s):
        sc += 1.0
    if re.match(r"^[A-Z][A-Za-z ]{1,20}:\s", s):
        sc += 3.0                      # "Website: ...", "Market: ..." lines are facts by construction
    elif len(s) < 40:
        sc -= 1.0
    return sc


def pick_facts(cands: list[str], n: int = FACTS_MAX, tax_path: str | None = None, allow_refs: bool = True,
               exclude: set[str] | None = None) -> list[str]:
    exclude = exclude or set()
    seen, pool = set(), []
    for i, s in enumerate(cands):
        key = s.lower()
        if key in seen or s in exclude or len(s) < 12:
            continue
        if not allow_refs and REFERENCE_TOKEN.search(s):
            continue
        seen.add(key)
        pool.append((score_sentence(s, tax_path, allow_refs), i, s))
    best = sorted(pool, key=lambda t: (-t[0], t[1]))[:n]
    return [clip(s, FACT_MAX) for _, _, s in sorted(best, key=lambda t: t[1])]


def make_summary(sents: list[str], limit_sentences: int = 2) -> tuple[str, set[str]]:
    used, parts = set(), []
    for s in sents:
        if len(parts) >= limit_sentences:
            break
        c = clip(s, SUMMARY_QUOTE_MAX)
        if sum(len(p) + 1 for p in parts) + len(c) > SUMMARY_MAX:
            break
        parts.append(c)
        used.add(s)
    return " ".join(parts), used


def item_topics(title: str, texts: list[str], tax_path: str | None = None, extra: Counter | None = None,
                limit: int = 5) -> list[str]:
    body = Counter()
    for t in texts:
        body.update(topic_counts(t, tax_path))
    head = topic_counts(title, tax_path)
    short = sum(word_count(t) for t in texts) < 80
    c: Counter = Counter()
    for slug, n in body.items():
        if n >= 2 or short or slug in head:
            c[slug] += n
    for slug, n in head.items():
        c[slug] += 2 * n
    if extra:
        c.update(extra)
    return [s for s, _ in sorted(c.items(), key=lambda kv: (-kv[1], kv[0]))[:limit]]


def _dates(evs: list[Evidence]) -> list[str]:
    return sorted(e.date for e in evs if e.date)


def _plural(n: int, one: str, many: str | None = None) -> str:
    return f"{n} {one if n == 1 else (many or one + 's')}"


# ---------------------------------------------------------------- heuristic extractor

class HeuristicExtractor:
    name = "heuristic"

    def __init__(self, taxonomy_path: str | None = None, max_topic_skills: int = 5, max_learning: int = 2,
                 max_repos: int = 4, max_posts: int = 4):
        self.tax = taxonomy_path
        self.max_topic_skills = max_topic_skills
        self.max_learning = max_learning
        self.max_repos = max_repos
        self.max_posts = max_posts

    # -- public
    def extract(self, owner: dict, evidence: list[Evidence]) -> list[dict]:
        items: list[dict] = []
        items += self._topic_skills(evidence)
        items += self._notes(evidence)
        items += self._repos(evidence)
        items += self._x_posts(evidence)
        items += self._memory_sections(evidence)
        return self._dedupe(items)

    # -- notes (folder connector)
    def _notes(self, evidence: list[Evidence]) -> list[dict]:
        by_file: dict[str, list[Evidence]] = defaultdict(list)
        for ev in evidence:
            if ev.connector == "folder":
                by_file[ev.meta.get("file", ev.locator)].append(ev)
        out = []
        for f in sorted(by_file):
            evs = sorted(by_file[f], key=lambda e: e.meta.get("section_index", 0))
            main: list[Evidence] = []
            for ev in evs:
                role = special_role(ev)
                if role:
                    out.append(self._special_item(role, ev))
                else:
                    main.append(ev)
            if main:
                out.append(self._note_item(main))
        return out

    def _special_item(self, role: str, ev: Evidence) -> dict:
        title = clip(ev.meta.get("heading") or ev.title, 160)
        sents = sentences(ev.text)
        summary, used = make_summary(sents, 2)
        facts = pick_facts([s for s in sents if s not in used], 4, self.tax)
        topics = item_topics(title, [ev.text], self.tax)
        return {"section": role, "title": title, "summary": summary, "facts": facts, "topics": topics,
                "evidence_ids": [ev.id]}

    def _note_item(self, evs: list[Evidence]) -> dict:
        first = evs[0]
        h1 = first.meta.get("h1") or first.title
        tags = set(first.meta.get("tags") or [])
        if "now" in tags or NOW_RX.match(h1):
            section = "working_on"
        elif "project" in tags:
            section = "project"
        else:
            section = "note"
        all_sents: list[str] = []
        for ev in evs:
            all_sents += sentences(ev.text)
        summary, used = make_summary(all_sents, 2)
        if section == "working_on":
            # one fact per sub-heading: "Heading: first sentence"
            facts = []
            for ev in evs:
                head, ss = ev.meta.get("heading"), sentences(ev.text)
                if head and ss:
                    facts.append(clip(f"{head}: {ss[0]}", FACT_MAX))
            facts = facts[:FACTS_MAX] or pick_facts([s for s in all_sents if s not in used], FACTS_MAX, self.tax)
        else:
            facts = pick_facts([s for s in all_sents if s not in used], FACTS_MAX, self.tax)
        topics = item_topics(h1, [e.text for e in evs] + [e.meta.get("heading") or "" for e in evs], self.tax)
        return {"section": section, "title": clip(h1, 160), "summary": summary, "facts": facts, "topics": topics,
                "evidence_ids": [e.id for e in evs]}

    # -- github repositories
    def _repos(self, evidence: list[Evidence]) -> list[dict]:
        repos = [e for e in evidence if e.connector == "github" and not e.meta.get("profile")]
        repos = sorted(repos, key=lambda e: (e.meta.get("pushed_at") or "", e.title), reverse=True)[: self.max_repos]
        out = []
        for ev in repos:
            m = ev.meta
            desc = m.get("description") or ""
            title = clip(f"{ev.title}: {desc}" if desc else ev.title, 120)
            readme = ev.text[len(desc):] if desc and ev.text.startswith(desc) else ev.text
            rs = sentences(readme)
            lang = m.get("language") or "GitHub"
            head = f"Public {lang} repository, {_plural(int(m.get('stars') or 0), 'star')}, last push {ev.date}."
            first, used = make_summary(rs, 1)
            summary = clip(f"{head} {first}".strip(), SUMMARY_MAX)
            facts = pick_facts([s for s in rs if s not in used], 4, self.tax)
            if m.get("homepage"):
                facts = (facts + [f"Homepage: {m['homepage']}"])[-FACTS_MAX:]
            et = evidence_topics(ev, self.tax)
            topics = [s for s, _ in sorted(et.items(), key=lambda kv: (-kv[1], kv[0]))[:5]]
            out.append({"section": "project", "title": title, "summary": summary, "facts": facts,
                        "topics": topics, "evidence_ids": [ev.id]})
        return out

    # -- x posts
    def _x_posts(self, evidence: list[Evidence]) -> list[dict]:
        posts = [e for e in evidence if e.connector == "x"]
        if not posts:
            return []
        handle = posts[0].meta.get("handle", "")
        c: Counter = Counter()
        for p in posts:
            c.update(topic_counts(p.text, self.tax))
        top = [s for s, _ in sorted(c.items(), key=lambda kv: (-kv[1], kv[0]))[:5]]
        dates = _dates(posts)
        about = ", ".join(topic_label(s, self.tax) for s in top[:3]) or "various topics"
        summary = f"{_plural(len(posts), 'public post')} on X from {dates[0]} to {dates[-1]}, mostly about {about}."
        recent = sorted(posts, key=lambda e: (e.date or "", e.id), reverse=True)[: self.max_posts]
        facts = [clip(p.text, FACT_MAX) for p in recent]
        return [{"section": "note", "title": f"Public posts on X (@{handle})", "summary": clip(summary, SUMMARY_MAX),
                 "facts": facts, "topics": top, "evidence_ids": [p.id for p in posts]}]

    # -- topic skills aggregated over all non-restricted sources
    def _topic_skills(self, evidence: list[Evidence]) -> list[dict]:
        support: dict[str, list[Evidence]] = defaultdict(list)
        for ev in evidence:
            if is_restricted(ev) or special_role(ev) == "looking_for" or ev.connector == "x":
                continue
            if ev.connector == "memory_export" and (ev.meta or {}).get("memory_section") == "looking_for":
                continue                       # a need is not a capability
            if ev.connector == "github" and ev.meta.get("profile"):
                continue
            for slug in evidence_topics(ev, self.tax):
                support[slug].append(ev)
        # Self-reported evidence (memory_export) reinforces topics that other sources already carry; it never
        # creates or displaces a topic skill by itself (selection runs over the other evidence only).
        indep = {s: [e for e in evs if e.connector != "memory_export"] for s, evs in support.items()}
        weights = {s: sum(KIND_WEIGHT[e.kind] for e in evs) for s, evs in indep.items()}
        strong = [s for s, evs in indep.items() if any(e.kind in ("built", "wrote") for e in evs) and weights[s] >= 4]
        strong = sorted(strong, key=lambda s: (-weights[s], s))[: self.max_topic_skills]
        learning = [s for s, evs in support.items() if s not in strong and all(e.kind == "asked" for e in evs)
                    and all(e.connector in ("chat_export", "memory_export") for e in evs)
                    and any(e.connector == "chat_export" for e in evs)]
        def strength(s):
            return sum(topic_counts(e.title + " " + e.text, self.tax).get(s, 0) for e in indep[s])
        picked, seen_sets = [], []
        for s in sorted(learning, key=lambda s: (-len(indep[s]), -strength(s), s)):
            ids = {e.id for e in indep[s]}
            if ids in seen_sets:
                continue                       # same questions already explain another topic
            seen_sets.append(ids)
            picked.append(s)
        learning = picked[: self.max_learning]
        out = [self._skill_item(s, support[s]) for s in strong]
        out += [self._learning_item(s, support[s]) for s in learning]
        return out

    def _skill_item(self, slug: str, evs: list[Evidence]) -> dict:
        label = topic_label(slug, self.tax)
        rank = {"built": 0, "wrote": 1, "asked": 2}
        others = [e for e in evs if e.connector != "memory_export"]
        if others and all(e.public or str((e.meta or {}).get("cb_access") or "").lower() == "public" for e in others):
            evs = others                       # an item that is public by its sources stays free of self-reports
        evs = sorted(evs, key=lambda e: (rank[e.kind], e.connector, e.locator))
        repos = [e for e in evs if e.connector == "github"]
        notes = sorted({e.meta.get("file") for e in evs if e.connector == "folder"})
        chat_w = [e for e in evs if e.connector == "chat_export" and e.kind == "wrote"]
        chat_a = [e for e in evs if e.connector == "chat_export" and e.kind == "asked"]
        maps = [e for e in evs if e.connector == "expertise_map" and e.kind == "wrote"]
        mem = [e for e in evs if e.connector == "memory_export"]
        parts = []
        if repos:
            parts.append(f"{_plural(len(repos), 'public repository', 'public repositories')} "
                         f"({', '.join(e.title for e in repos[:3])})")
        if notes:
            parts.append(_plural(len(notes), "own note"))
        if chat_w:
            parts.append(_plural(len(chat_w), "explanation") + " written in AI chats")
        if maps:
            lv = maps[0].meta.get("level")
            parts.append(f"an expertise-map entry '{maps[0].meta.get('skill')}'" + (f" (level {lv}/100)" if lv is not None else ""))
        if chat_a:
            parts.append(_plural(len(chat_a), "question") + " asked in AI chats")
        if mem:
            parts.append(_plural(len(mem), "line") + " of an assistant memory export (self-reported)")
        dates = _dates(evs)
        span = f" Evidence dated {dates[0]} to {dates[-1]}." if len(set(dates)) > 1 else (f" Evidence dated {dates[0]}." if dates else "")
        # facts: sentences that mention the topic, strongest sources first, no reference numbers
        rx_hits = []
        for e in evs:
            if e.kind == "asked" and e.connector in ("chat_export", "memory_export"):
                continue                       # questions are not facts about a skill
            if e.connector == "memory_export":
                continue                       # self-reported lines are counted in the summary, not quoted
            if e.connector == "expertise_map" and e.kind == "wrote":
                continue                       # the map record becomes one dedicated fact below
            for s in sentences(e.text):
                if slug in topic_counts(s, self.tax):
                    rx_hits.append(s)
        facts = pick_facts(rx_hits, 4, self.tax, allow_refs=False)
        for m in maps[:1]:
            mm = m.meta
            if mm.get("level") is not None:
                band = f", {mm['band']}" if mm.get("band") else ""
                facts.insert(0, clip(f"Expertise map: {mm.get('skill')} at level {mm['level']}/100{band}"
                                     f" (self-evaluation {m.date}).", FACT_MAX))
            if mm.get("gaps"):
                facts.append(clip("Known gap from the expertise map: " + ", ".join(mm["gaps"]) + ".", FACT_MAX))
        facts = facts[:FACTS_MAX]
        lead = f"{label}: shown in " + ", ".join(parts) + "." + span
        example = clip(facts[0], SUMMARY_QUOTE_MAX) if facts else ""
        summary = clip(lead + (f" Example: {example}" if example and len(lead) + len(example) < 380 else ""), SUMMARY_MAX)
        return {"section": "skill", "title": label, "summary": summary, "facts": facts, "topics": [slug],
                "evidence_ids": [e.id for e in evs]}

    def _learning_item(self, slug: str, evs: list[Evidence]) -> dict:
        label = topic_label(slug, self.tax)
        evs = sorted(evs, key=lambda e: (e.date or "", e.locator))
        dates = _dates(evs)
        when = dates[0] if len(set(dates)) <= 1 else f"{dates[0]} to {dates[-1]}"
        where = "in AI chats" if all(e.connector == "chat_export" for e in evs) else (
            "according to an assistant memory export (self-reported)" if all(e.connector == "memory_export" for e in evs)
            else "in AI chats and an assistant memory export")
        summary = (f"Asked {_plural(len(evs), 'question')} about {label} {where} ({when}); "
                   f"not yet shown in own notes, code or posts.")
        facts = [clip("Asked: " + e.text, FACT_MAX) for e in evs[:FACTS_MAX]]
        return {"section": "skill", "title": f"Exploring {label}", "summary": clip(summary, SUMMARY_MAX),
                "facts": facts, "topics": [slug], "evidence_ids": [e.id for e in evs]}

    # -- memory export: working_on / looking_for / can_give lines become one item per section
    MEMORY_SECTION_TITLE = {"working_on": "Working on (assistant memory export)",
                            "looking_for": "Looking for (assistant memory export)",
                            "can_give": "Can help with (assistant memory export)"}

    def _memory_sections(self, evidence: list[Evidence]) -> list[dict]:
        by_sec: dict[str, list[Evidence]] = defaultdict(list)
        for ev in evidence:
            sec = (ev.meta or {}).get("memory_section")
            if ev.connector == "memory_export" and sec in self.MEMORY_SECTION_TITLE and not is_restricted(ev):
                by_sec[sec].append(ev)
        out = []
        for sec in ("working_on", "looking_for", "can_give"):
            evs = sorted(by_sec.get(sec, []), key=lambda e: (e.date or "", e.locator), reverse=True)
            if not evs:
                continue
            dates = _dates(evs)
            span = f" ({dates[0]} to {dates[-1]})" if len(set(dates)) > 1 else (f" ({dates[0]})" if dates else "")
            summary = (f"{_plural(len(evs), 'line')} from the owner's own assistant memory export{span}, "
                       f"self-reported and read by the owner before saving. Example: {clip(evs[0].text, SUMMARY_QUOTE_MAX)}")
            facts = [clip(e.text, FACT_MAX) for e in evs[:FACTS_MAX]]
            extra: Counter = Counter()
            for e in evs:
                extra.update(evidence_topics(e, self.tax))
            topics = item_topics(self.MEMORY_SECTION_TITLE[sec], [e.text for e in evs], self.tax, extra)
            out.append({"section": sec, "title": self.MEMORY_SECTION_TITLE[sec], "summary": clip(summary, SUMMARY_MAX),
                        "facts": facts, "topics": topics, "evidence_ids": [e.id for e in evs]})
        return out

    @staticmethod
    def _dedupe(items: list[dict]) -> list[dict]:
        seen: Counter = Counter()
        order = {s: i for i, s in enumerate(SECTIONS)}
        out = []
        for it in items:
            key = (it["section"], it["title"].lower())
            seen[key] += 1
            if seen[key] > 1:
                it = dict(it, title=f"{it['title']} ({seen[key]})")
            out.append(it)
        return sorted(out, key=lambda it: order[it["section"]])     # stable: keeps source order inside a section


# ---------------------------------------------------------------- llm extractor

LLM_SYSTEM = ("You compress a person's evidence into Context Card items. Use only the evidence given. "
              "Return JSON {\"items\": [{\"section\": one of skill|project|working_on|looking_for|can_give|note, "
              "\"title\": short, \"summary\": <= 400 characters, no quote longer than 120 characters, "
              "\"facts\": <= 5 statements of <= 200 characters, \"topics\": taxonomy slugs, "
              "\"evidence_ids\": ids of the evidence the item rests on}]}. Every item must cite at least one "
              "evidence id from the input. Do not invent facts.")


class LLMExtractor:
    name = "llm"

    def __init__(self, backend, taxonomy_path: str | None = None, max_chars: int = 1500, model: str | None = None):
        self.backend = backend
        self.tax = taxonomy_path
        self.max_chars = max_chars
        self.model = model
        self.dropped: list[dict] = []
        self.last_request: dict | None = None

    def build_request(self, owner: dict, evidence: list[Evidence]) -> dict:
        ctx = {"task": "extract", "owner": {k: owner.get(k) for k in ("id", "kind", "display_name")},
               "sections": list(SECTIONS), "topics": sorted(load_taxonomy(self.tax)["topics"]),
               "evidence": [{"id": e.id, "connector": e.connector, "kind": e.kind, "title": e.title, "date": e.date,
                             "text": clip(e.text, self.max_chars),
                             "topics": list(evidence_topics(e, self.tax))[:5]} for e in evidence]}
        prompt = ("Build Context Card items from this evidence.\n\n<context_json>"
                  + json.dumps(ctx, ensure_ascii=False) + "</context_json>\n")
        return {"system": LLM_SYSTEM, "prompt": prompt, "context": ctx}

    def extract(self, owner: dict, evidence: list[Evidence]) -> list[dict]:
        self.dropped = []
        if not evidence:
            return []
        req = self.build_request(owner, evidence)
        self.last_request = req
        res = self.backend.complete(system=req["system"], prompt=req["prompt"], purpose="extract", json_mode=True,
                                    model=self.model)
        if not getattr(res, "ok", False):
            raise RuntimeError(f"llm extractor: backend failed: {getattr(res, 'error', '')}")
        data = res.data
        if not isinstance(data, dict):
            from .backends.base import parse_json_loose
            data = parse_json_loose(res.text or "") or {}
        return self.validate_items(data.get("items") or [], {e.id for e in evidence})

    def validate_items(self, raw_items: list, known_ids: set[str]) -> list[dict]:
        out = []
        for raw in raw_items:
            if not isinstance(raw, dict):
                self.dropped.append({"item": raw, "reason": "not an object"})
                continue
            ids = raw.get("evidence_ids") or [e.get("id") for e in raw.get("evidence", []) if isinstance(e, dict)]
            ids = [i for i in ids if isinstance(i, str)]
            unknown = [i for i in ids if i not in known_ids]
            if not ids or unknown:
                self.dropped.append({"item": raw.get("title"), "reason": "unknown evidence ids" if unknown else "no evidence"})
                continue
            section = raw.get("section")
            title = " ".join(str(raw.get("title") or "").split())
            if section not in SECTIONS or not title:
                self.dropped.append({"item": raw.get("title"), "reason": "bad section or empty title"})
                continue
            topics = []
            for t in raw.get("topics") or []:
                s = normalize_topic(str(t), self.tax)
                if s and s not in topics:
                    topics.append(s)
            out.append({"section": section, "title": clip(title, 160),
                        "summary": clip(str(raw.get("summary") or ""), SUMMARY_MAX),
                        "facts": [clip(str(f), FACT_MAX) for f in (raw.get("facts") or [])[:FACTS_MAX] if str(f).strip()],
                        "topics": topics[:5], "evidence_ids": list(dict.fromkeys(ids))})
        return HeuristicExtractor._dedupe(out)


def get_extractor(name: str, backend=None, **opts):
    if name == "heuristic":
        return HeuristicExtractor(**opts)
    if name == "llm":
        if backend is None:
            raise ValueError("llm extractor needs a backend")
        return LLMExtractor(backend, **opts)
    raise ValueError(f"unknown extractor {name!r}")
