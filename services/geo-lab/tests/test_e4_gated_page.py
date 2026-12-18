"""E4: the gated measurement on the page (DESIGN 12.3-12.7), on the dashboard fixture turned into a gated case:
question types with branded ones apart, base and stability sets, confirmed and rejected alternatives with reasons,
facts for an alternative (one via a shared list item), lead-demo gates."""
from __future__ import annotations

import copy
import json
import re
import unittest
from pathlib import Path

from geolab import dashboard

ROOT = Path(__file__).resolve().parents[1]
FIXTURE = ROOT / "tests" / "fixtures" / "report_full_fixture.json"

QTYPES = {"p01": "open_search", "p02": "ranking", "p03": "condition", "p04": "purchase", "p05": "comparison",
          "p06": "single_choice"}


def gated_report() -> dict:
    rep = json.loads(FIXTURE.read_text(encoding="utf-8"))
    full = rep["full"]
    for p in full["prompts"]:
        p["question_type"] = QTYPES[p["id"]]
        p["branded"] = p["id"] in ("p05", "p06")
    for a in full["answers"]:
        a["set"] = "base"
        a["status"] = "answered"
    extra = copy.deepcopy(next(a for a in full["answers"] if a["answer_id"] == "a-claude-cli-p01-r1"))
    extra.update({"answer_id": "a-claude-cli-p01-s1", "set": "stability", "rep": 3})
    lost = copy.deepcopy(next(a for a in full["answers"] if a["answer_id"] == "a-gemini-p02-r1"))
    lost.update({"answer_id": "a-gemini-p02-r2", "rep": 2, "status": "collection_error", "ok": False, "raw_text": "",
                 "error": "rc=1 timed out after 300 s"})
    full["answers"] += [extra, lost]
    full["confirmation"] = {"confirmed_by": "LEAD-B2", "confirmed_at": "2026-12-13T13:57:00", "mode": "lead-demo",
                            "items": {"market": True, "offer": True, "page_phrases": True, "alternatives": True}}
    full["approval"] = [{"content_hash": full["plan_version"]["content_hash"], "approved_by": "LEAD-B2",
                         "approved_at": "2026-12-13T13:58:00", "mode": "lead-demo"}]
    full["alternatives"]["alternatives"][0]["facts"] = {"price": "26 EUR/day", "capacity": 6}
    full["alternatives"]["alternatives"][1]["decision_note"] = "institution, not a coworking"
    full["alternatives"]["alternatives"].append(
        {"offer_id": "alt-03", "name": "BalticHub", "url": "https://baltichub.example/", "basis": "29 EUR/day",
         "status": "rejected", "decided_by": "LEAD-B2"})  # rejected without a written reason
    t = next(a for a in full["answers"] if a["answer_id"] == "a-gemini-p01-r1")["raw_text"]
    i = t.find("NordicDesk")
    phrase = t[i:t.find("\n", i)] if i >= 0 else "NordicDesk"
    full["facts"].append({"fact_id": "a-gemini-p01-r1:alt-01:mention:0", "answer_id": "a-gemini-p01-r1", "engine": "gemini",
                          "prompt_id": "p01", "kind": "mention", "offer_id": "alt-01", "phrase": phrase,
                          "span": [i, i + len(phrase)], "role": "recommended", "via_shared_item": True,
                          "shared_with": ["offer"], "cited_urls": [], "source": "model",
                          "validation": {"status": "valid", "checks": {}, "reasons": []},
                          "engine_meta": {"cmd": "should never show"}})
    full["metrics"].pop("by_question_type", None)
    return rep


class _Sections:
    def __init__(self, page: str):
        self.page = page

    def sec(self, sid: str) -> str:
        m = re.search(r'<section id="%s".*?</section>' % re.escape(sid), self.page, re.S)
        return re.sub(r"<[^>]+>", " ", m.group(0)) if m else ""

    def raw(self, sid: str) -> str:
        m = re.search(r'<section id="%s".*?</section>' % re.escape(sid), self.page, re.S)
        return m.group(0) if m else ""


class GatedPageTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.rep = gated_report()
        cls.page = dashboard.render(cls.rep)
        cls.s = _Sections(cls.page)

    def test_how_measured_says_who_confirmed_in_which_mode(self):
        hy = self.s.sec("sec-hygiene")
        self.assertIn("подтвердил LEAD-B2: подтверждено лидом для демо-прогона", hy)
        self.assertIn("альтернатив подтверждено 1, отклонено 2", hy)
        self.assertIn("запуск одобрил LEAD-B2: подтверждено лидом для демо-прогона", hy)
        self.assertIn(self.rep["full"]["plan_version"]["content_hash"][:12], hy)
        self.assertIn('href="#sec-gates"', self.s.raw("sec-hygiene"))

    def test_alternatives_decision_and_reason_for_every_rejection(self):
        g = self.s.sec("sec-gates")
        self.assertIn("подтверждена", g)
        self.assertIn("причина отказа: institution, not a coworking", g)
        self.assertIn("причина отказа: не записана", g)  # alt-03: the page says the reason is missing
        self.assertIn("capacity: 6; price: 26 EUR/day", g)
        self.assertIn("совпадает с версией плана", g)

    def test_offer_next_to_confirmed_alternative_per_engine(self):
        hl = self.s.raw("sec-headline")
        self.assertIn('id="offer-vs-alternatives"', hl)
        blk = re.search(r'id="offer-vs-alternatives".*?</div></div>|id="offer-vs-alternatives".*?<p class="cell-sub">', hl, re.S).group(0)
        self.assertIn("NordicDesk", blk)
        self.assertNotIn("Tallinn University", blk)  # rejected alternatives are not measured against
        self.assertIn("страница по таблице фактов", hl)
        # gemini: alt-01 recommended in 1 of the base non-branded gemini answers; the button carries the ids
        btn = re.search(r'data-metric="alt\.alt-01\.gemini\.recommendation"[^>]*', hl).group(0)
        self.assertIn('data-num-ids="a-gemini-p01-r1"', btn)
        den = re.search(r'data-den-ids="([^"]*)"', btn).group(1).split(",")
        self.assertNotIn("a-gemini-p02-r2", den)  # failed answer out of the denominator
        self.assertTrue(all("p05" not in d and "p06" not in d for d in den))  # branded out
        off = re.search(r'data-metric="alt\.offer\.claude-cli\.mention"[^>]*', hl).group(0)
        self.assertNotIn("a-claude-cli-p03-r1", re.search(r'data-den-ids="([^"]*)"', off).group(1))  # disputed fact out
        self.assertNotIn("a-claude-cli-p01-s1", off)  # stability set out of the shares

    def test_headline_v2_alternatives_preferred_when_report_has_them(self):
        rep = copy.deepcopy(self.rep)
        rep["headline_v2"] = {"sentences": ["x"],
                              "by_engine": {"gemini": {"mention": {"k": 3, "n": 5, "rate": 0.6, "ci95": [0.2, 0.9]}}},
                              "by_offer": {"alt-01": {"gemini": {
            "mention": {"k": 2, "n": 5, "rate": 0.4, "ci95": [0.1, 0.8]},
            "recommendation": {"k": 1, "n": 5, "rate": 0.2, "ci95": [0.0, 0.6]}}}}}
        page = dashboard.render(rep)
        self.assertIn("Источник чисел: report.headline_v2", page)
        self.assertIn("2 из 5", page)
        rep["headline_v2"].pop("by_engine")  # offer missing there: the whole table falls back to one other source
        self.assertNotIn("Источник чисел: report.headline_v2", dashboard.render(rep))

    def test_question_types_with_branded_apart(self):
        hl = self.s.raw("sec-headline")
        qt = re.search(r'id="question-types".*?<p class="cell-sub">Источник', hl, re.S).group(0)
        plain, _, branded = qt.partition('class="branded-apart"')
        for q in ("open_search", "ranking", "condition", "purchase"):
            self.assertIn(q, plain)
        for q in ("comparison", "single_choice"):
            self.assertNotIn(q, plain)
            self.assertIn(q, branded)
        self.assertIn("не входят в заголовок", branded)

    def test_funnel_by_engine_and_set(self):
        f = self.s.sec("sec-funnel")
        self.assertIn("claude-cli · stability (пересчёт по ответам)", f)
        self.assertIn("gemini · base (пересчёт по ответам)", f)
        row = re.search(r"gemini · base \(пересчёт по ответам\)\s*</code></th>(.*?)</tr>", self.s.raw("sec-funnel"), re.S).group(1)
        cells = re.findall(r'<td class="num">([^<]*)</td>', row)
        self.assertEqual(cells[:4], ["9", "8", "0", "1"])  # planned, received, no AI block, collection error

    def test_failed_answer_is_a_category_with_a_sentence(self):
        emb = dashboard.embedded_view(self.rep)
        a = next(x for x in emb["full"]["answers"] if x["answer_id"] == "a-gemini-p02-r2")
        self.assertEqual(a["error_category"], "timeout")
        self.assertNotIn("300 s", json.dumps(a, ensure_ascii=False))

    def test_drawer_data_and_wording_for_shared_item(self):
        emb = dashboard.embedded_view(self.rep)
        f = next(x for x in emb["full"]["facts"] if x.get("offer_id") == "alt-01")
        self.assertTrue(f["via_shared_item"])
        self.assertEqual(f["shared_with"], ["offer"])
        self.assertNotIn("engine_meta", f)  # facts through the allow-list too
        self.assertIn('" одним пунктом вместе с " + sharedWith(f, aid)', dashboard.JS)
        self.assertIn("OFFER_NAMES", dashboard.JS)
        span = f["span"]
        text = next(x for x in emb["full"]["answers"] if x["answer_id"] == "a-gemini-p01-r1")["raw_text"]
        self.assertEqual(text[span[0]:span[1]], f["phrase"])

    def test_absent_gate_keys_say_so(self):
        rep = json.loads(FIXTURE.read_text(encoding="utf-8"))
        for k in ("confirmation", "approval", "plan_version", "alternatives"):
            rep["full"].pop(k, None)
        page = dashboard.render(rep)
        self.assertIn("план этого замера не проходил шаг подтверждения", page)
        self.assertNotIn('id="offer-vs-alternatives"', page)


if __name__ == "__main__":
    unittest.main()
