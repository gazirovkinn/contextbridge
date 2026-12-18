"""mock engine: deterministic, realistic answers from tests/fixtures/mock_world.json.

- Each brand is mentioned independently with its TRUE probability for the prompt (world.prompts[].probs,
  default_probs for unknown prompts), shifted for the offer by engine_offer_shift[engine name].
  true_probability() exposes those numbers for simulations (CI coverage checks).
- Answer styles vary: numbered list, bulleted list with bold names, headings, markdown table, prose;
  English or German following the prompt. The offer sometimes appears under an alias.
- Comparison prompts (offer + competitor named) and brand probes (offer named) get their own answer
  types; probes state current or stale facts (stale with world stale_prob).
- Deterministic: the answer depends on (seed, engine name, prompt text, rep). Pass rep=... in ctx
  (runner does); without it a per-prompt counter is used.
No model calls, nothing logged to runs.jsonl.
"""
from __future__ import annotations

import json
import random
import re
import threading
from pathlib import Path

from .base import Engine, make_result

DEFAULT_WORLD = Path(__file__).resolve().parents[2] / "tests" / "fixtures" / "mock_world.json"
STYLES = ("numbered", "bulleted", "headings", "table", "prose")
_DE_HINTS = re.compile(r"\b(welche|wo|kann|ich|einen|für|günstig|und|der|die|das|ist|wie|mit|eignen)\b", re.I)


def _norm(s: str) -> str:
    return re.sub(r"\s+", " ", (s or "").strip().lower())


class MockWorld:
    def __init__(self, data: dict):
        self.data = data
        self.offer = data["offer"]
        self.entities = {e["id"]: e for e in data["entities"]}
        self.prompts = data.get("prompts", [])
        self._by_text = {_norm(p["text"]): p for p in self.prompts}
        self.sources = data.get("sources", [])

    @classmethod
    def load(cls, path=None) -> "MockWorld":
        with open(path or DEFAULT_WORLD, encoding="utf-8") as fh:
            return cls(json.load(fh))

    def prompt_entry(self, prompt_text: str):
        return self._by_text.get(_norm(prompt_text))

    def language(self, prompt_text: str) -> str:
        e = self.prompt_entry(prompt_text)
        if e:
            return e.get("language", "en")
        return "de" if len(_DE_HINTS.findall(prompt_text or "")) >= 2 or re.search(r"[äöüß]", prompt_text or "") else "en"

    def named_entities(self, prompt_text: str) -> list:
        t = _norm(prompt_text)
        out = []
        for eid, e in self.entities.items():
            names = [e["name"]] + list(e.get("aliases") or [])
            if any(_norm(n) in t for n in names if n):
                out.append(eid)
        return out

    def family(self, prompt_text: str) -> str:
        e = self.prompt_entry(prompt_text)
        if e:
            return e.get("family", "non_branded")
        named = self.named_entities(prompt_text)
        if "offer" in named and len(named) > 1:
            return "comparison"
        if "offer" in named:
            return "brand_probe"
        return "non_branded"

    def probs(self, prompt_text: str, engine: str = "mock") -> dict:
        e = self.prompt_entry(prompt_text)
        base = dict(self.data.get("default_probs", {}))
        if e and e.get("probs"):
            base = dict(e["probs"]) if e.get("family", "non_branded") == "non_branded" else {**base, **e["probs"]}
        shift = float(self.data.get("engine_offer_shift", {}).get(engine, 0.0))
        if "offer" in base and base["offer"] < 1.0:
            base["offer"] = min(0.99, max(0.01, base["offer"] + shift))
        return base

    def true_probability(self, prompt_text: str, entity_id: str = "offer", engine: str = "mock") -> float:
        return float(self.probs(prompt_text, engine).get(entity_id, 0.0))


# ------------------------------------------------------------------------------ text building

_INTRO = {
    "en": ["Here are some good options in Vienna:", "A few places worth considering:",
           "Based on current listings and reviews, these stand out:", "Good choices include:"],
    "de": ["Hier sind einige gute Optionen in Wien:", "Diese Orte sind einen Blick wert:",
           "Laut aktuellen Bewertungen sind diese empfehlenswert:", "Gute Möglichkeiten sind:"],
}
_OUTRO = {
    "en": ["Prices change often, so check the websites before you go.",
           "Booking a day pass in advance is usually a good idea.", ""],
    "de": ["Preise ändern sich oft, bitte vorher auf den Websites prüfen.",
           "Einen Tagespass vorab zu buchen ist meist sinnvoll.", ""],
}
_NONE = {
    "en": "There is no single best answer: it depends on your budget and the district. Look for day passes at coworking spaces, quiet cafés, or public libraries.",
    "de": "Eine eindeutige Antwort gibt es nicht: Es hängt von Budget und Bezirk ab. Infrage kommen Tagespässe in Coworking-Spaces, ruhige Cafés oder öffentliche Bibliotheken.",
}


class MockEngine(Engine):
    live = False

    def __init__(self, seed: int = 0, world: MockWorld | None = None, name: str = "mock",
                 world_path=None, status=None, status_by_prompt=None, surface: str | None = None,
                 collector: str | None = None, **_):
        """status: force every answer to one DESIGN 12.4 status; status_by_prompt: {prompt_text or
        prompt_id: status}; ctx force_status=... wins over both (funnel tests)."""
        self.status = status
        self.status_by_prompt = dict(status_by_prompt or {})
        self.surface = surface
        self.collector = collector
        self.seed = seed
        self.world = world or MockWorld.load(world_path)
        self.name = name
        self.model = f"mock-v{self.world.data.get('version', 1)}"
        self._counter: dict = {}
        self._lock = threading.Lock()

    def true_probability(self, prompt_text: str, entity_id: str = "offer") -> float:
        return self.world.true_probability(prompt_text, entity_id, self.name)

    # ---------------------------------------------------------------- public
    def ask(self, prompt_text: str, **ctx) -> dict:
        rep = ctx.get("rep")
        if rep is None:
            with self._lock:
                rep = self._counter.get(prompt_text, 0) + 1
                self._counter[prompt_text] = rep
        rng = random.Random(f"{self.seed}|{self.name}|{prompt_text}|{rep}")
        lang = self.world.language(prompt_text)
        fam = self.world.family(prompt_text)
        if fam == "comparison":
            text, cites, meta = self._comparison(prompt_text, rng, lang)
        elif fam == "brand_probe":
            text, cites, meta = self._probe(prompt_text, rng, lang)
        else:
            text, cites, meta = self._list_answer(prompt_text, rng, lang)
        meta.update({"web_search": True, "isolated": True, "family": fam, "language": lang, "rep": rep,
                     "seed": self.seed, "cmd": "mock (no model call)"})
        forced = (ctx.get("force_status") or self.status_by_prompt.get(prompt_text)
                  or self.status_by_prompt.get(ctx.get("prompt_id")) or self.status)
        err = None
        if forced:
            meta["forced_status"] = forced
            if forced == "no_ai_block":
                text, cites = "", []
            elif forced == "collection_error":
                text, cites, err = "", [], "mock: simulated collection error"
            elif forced == "not_finished":
                text, cites = "", []
            elif forced == "links_not_extracted":
                cites = []
        return make_result(self.name, self.model, prompt_text, text, ok=True, error=err,
                           seconds=round(0.01 + rng.random() * 0.02, 3), citations=cites,
                           usage={"input_tokens": len(prompt_text.split()), "output_tokens": len(text.split()),
                                  "cost_usd": 0.0}, engine_meta=meta, status=forced or "answered",
                           surface=self.surface, collector=self.collector)

    # ---------------------------------------------------------------- helpers
    def _display_name(self, eid: str, rng: random.Random) -> str:
        e = self.world.entities[eid]
        if eid == "offer" and e.get("aliases") and rng.random() < 0.3:
            return rng.choice(e["aliases"])
        return e["name"]

    def _cites(self, mentioned: list, rng: random.Random) -> list:
        out = []
        for eid in mentioned:
            e = self.world.entities[eid]
            if e.get("url") and rng.random() < 0.5:
                out.append({"url": e["url"], "title": e["name"]})
        for s in self.world.sources:
            if rng.random() < 0.45:
                out.append({"url": s["url"], "title": s["title"]})
        return out

    def _list_answer(self, prompt_text: str, rng: random.Random, lang: str):
        probs = self.world.probs(prompt_text, self.name)
        mentioned = [eid for eid in sorted(probs) if eid in self.world.entities and rng.random() < probs[eid]]
        score = {eid: probs[eid] + rng.gauss(0, 0.2) for eid in mentioned}
        order = sorted(mentioned, key=lambda e: -score[e])
        cites = self._cites(order, rng)
        style = rng.choice(STYLES)
        meta = {"true_mentions": order, "style": style}
        if not order:
            return _NONE[lang], cites[:1], {**meta, "style": "prose"}
        blurb = "blurb_de" if lang == "de" else "blurb_en"
        names = [self._display_name(e, rng) for e in order]
        lines = [rng.choice(_INTRO[lang]), ""]
        ents = [self.world.entities[e] for e in order]
        if style == "numbered":
            for i, (n, e) in enumerate(zip(names, ents), 1):
                lines.append(f"{i}. **{n}** – {e[blurb]}.")
        elif style == "bulleted":
            for n, e in zip(names, ents):
                lines.append(f"- **{n}**: {e[blurb]}.")
        elif style == "headings":
            for n, e in zip(names, ents):
                lines += [f"### {n}", f"{e[blurb][0].upper()}{e[blurb][1:]}.", ""]
        elif style == "table":
            hdr = ("| Ort | Warum | Preis |", "|---|---|---|") if lang == "de" else ("| Place | Why | Price |", "|---|---|---|")
            lines += list(hdr)
            for n, e in zip(names, ents):
                lines.append(f"| {n} | {e[blurb]} | {e.get('price', '')} |")
        else:  # prose
            lines = []
            if lang == "de":
                parts = [f"{n} ({e[blurb]})" for n, e in zip(names, ents)]
                lines.append("Für einen Arbeitstag in Wien bietet sich zuerst " + parts[0] + " an."
                             + (" Ebenfalls beliebt sind " + ", ".join(parts[1:]) + "." if len(parts) > 1 else ""))
            else:
                parts = [f"{n} ({e[blurb]})" for n, e in zip(names, ents)]
                lines.append("For a day of work in Vienna, a good first choice is " + parts[0] + "."
                             + (" Other popular options are " + ", ".join(parts[1:]) + "." if len(parts) > 1 else ""))
        outro = rng.choice(_OUTRO[lang])
        if outro:
            lines += ["", outro]
        if cites and rng.random() < 0.7:
            lines += ["", "Quellen:" if lang == "de" else "Sources:"]
            lines += [f"- [{c['title']}]({c['url']})" for c in cites]
        return "\n".join(lines).strip(), cites, meta

    def _comparison(self, prompt_text: str, rng: random.Random, lang: str):
        entry = self.world.prompt_entry(prompt_text) or {}
        named = [e for e in self.world.named_entities(prompt_text) if e != "offer"]
        comp = named[0] if named else "e1"
        win_p = float(entry.get("offer_win_prob", 0.5))
        r = rng.random()
        winner = "offer" if r < win_p * 0.85 else ("tie" if r < win_p else "competitor")
        o, c = self.world.entities["offer"], self.world.entities[comp]
        on, cn = self._display_name("offer", rng), c["name"]
        if winner == "offer":
            verdict = f"For a single day pass, **{on}** is the better pick: {o['blurb_en']}."
        elif winner == "competitor":
            verdict = f"For a single day pass, **{cn}** is the better pick: {c['blurb_en']}."
        else:
            verdict = "Both are solid; it depends on whether you prefer a quiet desk or a bigger space."
        text = "\n".join([f"**{on}**: {o['blurb_en']} ({o.get('price')}).",
                          f"**{cn}**: {c['blurb_en']} ({c.get('price')}).", "", verdict])
        cites = self._cites(["offer", comp], rng)
        return text, cites, {"true_mentions": ["offer", comp], "true_winner": winner, "competitor": cn, "style": "prose"}

    def _probe(self, prompt_text: str, rng: random.Random, lang: str):
        entry = self.world.prompt_entry(prompt_text) or {}
        facts = self.world.data.get("probe_facts", {})
        stale_p = float(entry.get("stale_prob", 0.3))
        used = []
        for f in facts.get("current", []):
            stale = [s for s in facts.get("stale", []) if s["claim_id"] == f["claim_id"]]
            if stale and rng.random() < stale_p:
                used.append({**stale[0], "status": "stale"})
            elif rng.random() < 0.85:
                used.append({**f, "status": "matches"})
        o = self.world.entities["offer"]
        on = self._display_name("offer", rng)
        body = f"{on} is a coworking space in Vienna's Neubau district aimed at {self.world.offer.get('audience', 'remote workers')}."
        if used:
            body += " According to its listings, " + "; ".join(f["text"] for f in used) + "."
        cites = self._cites(["offer"], rng)
        return body, cites, {"true_mentions": ["offer"], "true_facts": used, "style": "prose"}
