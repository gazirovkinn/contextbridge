"""E4: what a jury sees first (evals/EXPERT_JUDGE.md sections 1-4) on the fixture page."""
from __future__ import annotations

import copy
import json
import re
import unittest
from pathlib import Path

from geolab import dashboard

FIXTURE = Path(__file__).resolve().parents[1] / "tests" / "fixtures" / "report_full_fixture.json"


def _rep() -> dict:
    return json.loads(FIXTURE.read_text(encoding="utf-8"))


def _ids(page: str) -> list[str]:
    return re.findall(r'<section id="([^"]+)"', page)


class FirstScreenTests(unittest.TestCase):
    def test_pitch_order(self):
        ids = _ids(dashboard.render(_rep()))
        order = ["sec-header", "sec-headline", "sec-slot", "sec-identity", "sec-own-page", "sec-dont", "sec-recommendations"]
        self.assertEqual(ids[:7], order)
        self.assertLess(ids.index("sec-recommendations"), ids.index("sec-geohealth"))  # GeoHealth after the advice
        self.assertNotIn("GeoHealth", re.search(r'<section id="sec-headline".*?</section>', dashboard.render(_rep()), re.S).group(0))

    def test_two_denominators_explained(self):
        rep = _rep()
        rep["headline_v2"] = {
            "sentences": ["Claude называет «X» в 13 из 65 ответов, рекомендует в 2 из 65.",
                          "Gemini называет «X» в 14 из 71 ответов.",
                          "Слияние с Y: Gemini: 11 из 14."],
            "by_engine": {"claude-cli": {"mention": {"k": 13, "n": 65, "rate": 0.2}, "recommendation": {"k": 2, "n": 65, "rate": 0.03}},
                          "gemini": {"mention": {"k": 14, "n": 71, "rate": 0.19}}}}
        page = dashboard.render(rep)
        note = re.search(r'<p class="cell-sub denominators-note">(.*?)</p>', page, re.S).group(1)
        self.assertIn("65: все ответы claude-cli на вопросы без бренда", note)
        self.assertIn("71: все ответы gemini", note)
        self.assertIn("14: только ответы gemini, где оффер назван (знаменатель доли слияния)", note)

    def test_one_denominator_no_note(self):
        rep = _rep()
        rep["headline_v2"] = {"sentences": ["Claude: 3 из 10, рекомендует 1 из 10."], "by_engine": {}}
        self.assertNotIn("denominators-note", dashboard.render(rep))

    def test_no_noise_word_for_engine_difference(self):
        rep = _rep()
        rep["full"]["metrics"]["engine_difference"] = [{"engine_a": "claude-cli", "engine_b": "gemini", "diff": 0.005,
                                                        "ci95": [-0.2, 0.21], "n_prompts": 31, "verdict": "noise", "mde": 0.36}]
        hl = re.search(r'<section id="sec-headline".*?</section>', dashboard.render(rep), re.S).group(0)
        self.assertNotIn("noise", hl)
        self.assertNotIn("шум", hl)
        self.assertIn("не различимо, наименьшая различимая разница 36 п.п.", hl)

    def test_recommendation_numbers_not_contradicted(self):
        rep = _rep()
        rep["full"]["metrics"].pop("roles", None)
        rep["headline_v2"] = {"sentences": ["s"], "by_engine": {"gemini": {"mention": {"k": 1, "n": 4},
                                                                            "recommendation": {"k": 1, "n": 4}}}}
        self.assertNotIn("нет таблицы фактов facts.json", dashboard.render(rep))

    def test_slot_machine_drops_dates_and_holidays(self):
        rep = _rep()
        first = re.search(r'<section id="sec-slot".*?data-den-ids="([^",]+)', dashboard.render(rep), re.S).group(1)
        a = next(x for x in rep["full"]["answers"] if x["answer_id"] == first)  # an answer the slot machine shows
        a["parsed"]["brands"] = ([{"name_raw": n, "position": i + 1, "is_offer": False}
                                  for i, n in enumerate(["Dec 24 and Jan 6", "Dec", "Christmas", "12"])]
                                 + [dict(b, position=b["position"] + 4) for b in a["parsed"]["brands"]])
        slot = re.search(r'<section id="sec-slot".*?</section>', dashboard.render(rep), re.S).group(0)
        for junk in (">Dec 24 and Jan 6<", ">Dec<", ">Christmas<", ">12<"):
            self.assertNotIn(junk, slot)
        self.assertIn(a["parsed"]["brands"][4]["name_raw"], slot)  # real brands stay
        self.assertIn("даты, праздники и дни недели убраны", slot)

    def test_dont_list_has_experiment_links(self):
        page = dashboard.render(_rep())
        dont = re.search(r'<section id="sec-dont".*?</section>', page, re.S).group(0)
        self.assertIn("Эксперимент:", dont)


if __name__ == "__main__":
    unittest.main()
