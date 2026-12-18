"""P2 points 1 and 2: client text is built in report.py (no rewriting in pipeline.verifiable_public).
Before P2: build_report kept the raw categories (quota, tool_refused) in failed_answers and full.answers, said
"Не получено 12 ответов" (files on disk) for the meeting room, "(15 вопросов, 60 ответов)" with no denominator,
read verdict not_enough_data as "различимо", and showed "наименьшая различимая разница 171 п.п."."""
import json
import os
import re
import unittest
from pathlib import Path

os.environ["GEOLAB_NO_LIVE"] = "1"

from geolab import report as R  # noqa: E402
from geolab.store import Store  # noqa: E402

DATA = Path(__file__).resolve().parents[1] / "data"
SAII = "m-saii-at-20261212-200050"
LOFFICE = "m-loffice-at-20261213-140015"
RAW_WORDS = ("tool_refused", "permission", "quota", "usage_limit", "отказал", "лимит использования")


def client_strings(rep):
    """Every string of report.json except answer texts (raw_text / parsed / prompts are engine or our material)."""
    out = []

    def walk(o, key=""):
        if isinstance(o, dict):
            for k, v in o.items():
                if k in ("raw_text", "parsed", "prompt_text", "text_raw", "snippet", "quote", "phrase", "phrase_raw",
                         "excerpt", "context", "operator_note"):
                    continue
                walk(v, k)
        elif isinstance(o, list):
            for v in o:
                walk(v, key)
        elif isinstance(o, str):
            out.append(o)
    walk(rep)
    return out


class TestDifferenceTexts(unittest.TestCase):
    def test_not_enough_data_never_distinguishable(self):
        d = {"engines": ["claude-cli", "gemini"], "verdict": "not_enough_data", "diff": 0.5, "ci95": [-0.36, 1.0],
             "mde": None, "text": "мало общих кластеров промптов: 2 (нужно не меньше 3)"}
        ru, en, _ = R.difference_texts(d)
        self.assertNotIn("различимо", ru.replace("не различимо", ""))
        self.assertTrue(ru.startswith("недостаточно данных"))
        self.assertIn("содержит 0", ru)
        self.assertTrue(en.startswith("not enough data"))

    def test_interval_with_zero_is_never_distinguishable(self):
        d = {"engines": ["claude-cli", "gemini"], "verdict": "distinguishable", "diff": 0.2, "ci95": [-0.1, 0.5]}
        ru, _, _ = R.difference_texts(d)
        self.assertFalse(ru.startswith("различимо"), ru)
        d = {"engines": ["claude-cli", "gemini"], "verdict": "distinguishable", "diff": 0.3, "ci95": [0.1, 0.5]}
        self.assertTrue(R.difference_texts(d)[0].startswith("различимо: Gemini минус Claude +30 п.п."))

    def test_mde_of_100pp_or_more_is_no_number(self):
        d = {"engines": ["claude-cli", "gemini"], "verdict": "not_distinguishable", "diff": 0.33, "ci95": [-1, 1],
             "mde": 1.7149, "n_a": 6, "n_b": 5}
        ru, en, extra = R.difference_texts(d)
        self.assertNotIn("171", ru)
        self.assertIn("не может различить никакую разницу между движками для этого интента", ru)
        self.assertIn("Claude: 6 ответов, Gemini: 5 ответов", ru)
        self.assertIn("171 п.п.", extra["mde_method_note"])
        self.assertFalse(extra["mde_shown"])
        d["mde"] = 0.82
        self.assertIn("наименьшая различимая разница 82 п.п.", R.difference_texts(d)[0])


@unittest.skipUnless((DATA / "measurements" / LOFFICE).exists(), "saved measurements not present")
class TestSavedReports(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        st = Store(DATA)
        cls.lo = R.build_report(st, LOFFICE, write=False)   # report.py alone, no pipeline rewriting
        cls.sa = R.build_report(st, SAII, write=False)

    def test_failed_answers_are_one_neutral_category(self):
        for rep in (self.lo, self.sa):
            fa = rep["full"]["failed_answers"] + [x for xs in rep["full"]["failed_answers_by_slice"].values()
                                                  for x in xs]
            self.assertTrue(fa)
            self.assertEqual({(x["category"], x["error"]) for x in fa}, {("not_received", R.NEUTRAL_FAIL_RU)})
            failed = [a for a in rep["full"]["answers"] if not a.get("ok")]
            blob = json.dumps(failed, ensure_ascii=False).lower()
            for w in RAW_WORDS:
                self.assertNotIn(w, blob, w)
            for s in client_strings({k: v for k, v in rep.items() if k != "full"}) + \
                    list(rep["full"].get("client_caveats_en") or []) + list(rep["full"].get("method_notes") or []):
                for w in RAW_WORDS:
                    self.assertNotIn(w, s.lower(), s)

    def test_not_received_counts_planned_minus_answered(self):
        cav = [c for c in self.lo["client_caveats"] if c.startswith("Не получено")]
        self.assertEqual(len(cav), 1)
        self.assertTrue(cav[0].startswith("Не получено 16 из 92 запланированных ответов (Claude: 2, Gemini: 14)"), cav)
        self.assertIn("4 потеряны при сбое", cav[0])
        en = [c for c in self.lo["full"]["client_caveats_en"] if "not received" in c]
        self.assertTrue(en[0].startswith("16 of 92 planned answers were not received"), en)
        sa = [c for c in self.sa["client_caveats"] if c.startswith("Не получено")]
        self.assertTrue(re.match(r"Не получено 7 из \d+ запрошенных ответов \(Claude: 5, Gemini: 2\)", sa[0]), sa)

    def test_sample_sentence_is_answered_of_planned(self):
        s = [c for c in self.lo["client_caveats"] if c.startswith("Заголовочные числа")][0]
        self.assertIn("16 вопросов; 53 ответов из 64 запланированных", s)   # 30 Claude + 23 Gemini of 2 x 16 x 2
        s = [c for c in self.sa["client_caveats"] if c.startswith("Заголовочные числа")][0]
        self.assertIn("32 вопросов; 136 ответов из ", s)                    # 65 + 71, main slice only
        self.assertEqual(self.lo["full"]["headline_base"],
                         {"questions": 16, "answered": 53, "planned": 64, "planned_kind": "planned"})

    def test_difference_wording_in_both_reports(self):
        for rep in (self.lo, self.sa):
            for d in rep["headline_v2"]["engine_by_intent"]["differences"]:
                ci = d.get("ci95") or [None, None]
                if d["text"].startswith("различимо"):
                    self.assertEqual(d["verdict"], "distinguishable")
                    self.assertTrue(ci[0] > 0 or ci[1] < 0, d)
                if d["verdict"] == "not_enough_data":
                    self.assertTrue(d["text"].startswith("недостаточно данных"), d["text"])
                m = re.search(r"наименьшая различимая разница (\d+) п\.п\.", d["text"])
                self.assertTrue(m is None or int(m.group(1)) < 100, d["text"])
            for s in rep["headline_v2"]["sentences"] + rep["caveats"]:
                m = re.search(r"наименьшая различимая разница (\d+) п\.п\.", s)
                self.assertTrue(m is None or int(m.group(1)) < 100, s)
        big = [d for d in self.lo["headline_v2"]["engine_by_intent"]["differences"] if (d.get("mde") or 0) >= 1
               and d["verdict"] == "not_distinguishable"]
        self.assertTrue(big)
        self.assertTrue(all("не может различить" in d["text"] and d.get("mde_method_note") for d in big))


if __name__ == "__main__":
    unittest.main()
