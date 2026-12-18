"""FIX1 point 5 (EXPERT_GEO_R2 B6): geo_report detail=summary leads with "named in k of n" and "recommended in
k of n" per engine with intervals and the look-alike sentence. Before FIX1 the first keys were job_id, offer, ...,
`scores` (top3_rate, avg_position) and `headline.by_engine.*.first_place_rate`; headline_v2 was the last key.
Read only: the HTTP server over the saved measurements on 127.0.0.1."""
import json
import os
import unittest

os.environ["GEOLAB_NO_LIVE"] = "1"

from tests.test_g1_http import REAL_DATA, SAII, ServerCase, call  # noqa: E402

LOFFICE = "m-loffice-at-20261213-140015"


@unittest.skipUnless((REAL_DATA / "measurements" / SAII / "report.json").exists(), "saved SAII measurement missing")
class TestReportLead(ServerCase):
    DATA = REAL_DATA

    def job(self, mid):
        _, ms = call(self.port, "geo_measurements")
        return next(m["job_id"] for m in ms["measurements"] if m["measurement_id"] == mid)

    def test_saii_lead_is_first_and_says_named_recommended_fusion(self):
        _, out = call(self.port, "geo_report", {"job_id": self.job(SAII)})
        self.assertEqual(next(iter(out)), "lead")
        s = out["lead"]["sentences"]
        self.assertEqual(s[:4], ["Claude names “SAII” in 13 of 65 answers (20%, 95% CI 8-41%).",
                                 "Claude recommends “SAII” in 0 of 65 answers (0%, 95% CI 0-6%).",
                                 "Gemini names “SAII” in 14 of 71 answers (19%, 95% CI 9-37%).",
                                 "Gemini recommends “SAII” in 8 of 67 answers (12%, 95% CI 4-30%)."])
        self.assertIn("AI Society Vienna", s[4])
        self.assertIn("11 of 14", s[4])
        lead_text = json.dumps(out["lead"])
        for word in ("first place", "top3", "avg_position", "position"):
            self.assertNotIn(word, lead_text)
        text = json.dumps(out, ensure_ascii=False)
        self.assertNotIn("first_place_rate", json.dumps(out.get("headline")))
        self.assertLess(text.index('"lead"'), text.index('"scores"'))
        self.assertIn("unstable", out["scores_note"])

    def test_meeting_room_lead(self):
        _, out = call(self.port, "geo_report", {"job_id": self.job(LOFFICE)})
        s = out["lead"]["sentences"]
        self.assertIn("Gemini называет «LOFFICE» в 7 из 23 ответов (29%, 95% ДИ 12-56%).", s)
        self.assertIn("Gemini рекомендует «LOFFICE» в 0 из 23 ответов (0%, 95% ДИ 0-17%).", s)
        self.assertIn("Claude называет «LOFFICE» в 0 из 30 ответов (0%, 95% ДИ 0-13%).", s)


if __name__ == "__main__":
    unittest.main()
