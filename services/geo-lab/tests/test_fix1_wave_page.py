"""FIX1 point 6 (EXPERT_GEO_R2 B7): after a third engine is added as a wave, the first screen keeps the opening
sentence of the measurement and its date; the wave gets its own sentence and its own date row.
Before FIX1 (mock wave on a copy): the lede became "Мы 232 раза задали ... (27 из 232)" and "Дата замера" became
the time of the wave. Fast form: the stored SAII report with a Grok wave added to its numbers in memory (the
full rebuild after a mock wave was checked by hand, see _status/FIX1.md; it takes about 35 s)."""
import copy
import json
import os
import re
import unittest
from pathlib import Path

os.environ["GEOLAB_NO_LIVE"] = "1"

from geolab import dashboard  # noqa: E402
from geolab.report import _measured_at  # noqa: E402

DATA = Path(__file__).resolve().parents[1] / "data"
SAII = "m-saii-at-20261212-200050"


def lede(html: str) -> str:
    return re.search(r'<p class="lead-sentence">(.*?)</p>', html, re.S).group(1)


@unittest.skipUnless((DATA / "measurements" / SAII / "report.json").exists(), "saved SAII measurement missing")
class TestWavePage(unittest.TestCase):
    def setUp(self):
        self.rep = json.loads((DATA / "measurements" / SAII / "report.json").read_text(encoding="utf-8"))

    def with_grok_wave(self):
        rep = copy.deepcopy(self.rep)
        hv = rep["headline_v2"]
        hv["by_engine"]["xai"] = {"mention": {"k": 30, "n": 64, "rate": 0.47, "ci95": [0.3, 0.6]}}
        hv["identity_fusion"]["xai"] = {"k": 14, "n": 30, "rate": 0.47, "ci95": [0.3, 0.6]}
        rep["full"].setdefault("plan", {})["added_engines"] = [
            {"engine": "xai", "reps": 2, "questions": "headline", "added_at": "2026-12-18T11:00:00+01:00"}]
        return rep

    def test_lede_and_big_number_stay_and_the_wave_has_its_own_sentence(self):
        html0 = dashboard.render(self.rep)
        html1 = dashboard.render(self.with_grok_wave())
        self.assertIn("Мы 136 раз задали", lede(html0))
        self.assertEqual(lede(html1), lede(html0))
        big = re.compile(r'<span class="lead-big">(.*?)</span>')
        self.assertEqual(big.search(html1).group(1), "11 из 14")
        self.assertIn("Добавленная волна Grok (2026-12-18): «SAII» назван в 30 из 64 ответов на те же вопросы", html1)
        self.assertIn("ещё не размечена", html1)
        self.assertIn("<dt>Волна Grok</dt>", html1)

    def test_measurement_date_ignores_an_added_wave(self):
        answers = [{"engine": "claude-cli", "ts": "2026-12-12T20:10:00+00:00"},
                   {"engine": "gemini", "ts": "2026-12-13T13:19:37+00:00"},
                   {"engine": "xai", "ts": "2026-12-18T10:00:00+00:00"}]
        plan = {"added_engines": [{"engine": "xai", "reps": 2}]}
        self.assertEqual(_measured_at(answers, {}, plan), "2026-12-13T13:19:37+00:00")
        self.assertEqual(_measured_at(answers, {}, {}), "2026-12-18T10:00:00+00:00")


if __name__ == "__main__":
    unittest.main()
