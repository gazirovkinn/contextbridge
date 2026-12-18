"""P2 point 4: phrase_verbatim ignores Markdown marks, so the report carries the exact raw slice at the stored span
(phrase_raw) and a flag when phrase and slice differ only by Markdown marks. Before P2 no fact row in report.json had
phrase_raw. Validation in facts.py is unchanged."""
import json
import os
import unittest
from pathlib import Path

os.environ["GEOLAB_NO_LIVE"] = "1"

from geolab import report as R  # noqa: E402
from geolab.store import Store  # noqa: E402

DATA = Path(__file__).resolve().parents[1] / "data"
MIDS = ("m-saii-at-20261212-200050", "m-loffice-at-20261213-140015")


class TestPhraseRawFields(unittest.TestCase):
    def test_markdown_only_difference_is_flagged(self):
        raw = "Fazit: **Pick LOFFICE Wien** for the team."
        f = R.phrase_raw_fields("**Pick LOFFICE Wien** for", [9, 32], raw)
        self.assertEqual(f["phrase_raw"], "Pick LOFFICE Wien** for")
        self.assertTrue(f["phrase_differs"])
        self.assertTrue(f["phrase_differs_markdown_only"])
        f = R.phrase_raw_fields("Pick LOFFICE Wien", [9, 26], "Fazit: **Pick LOFFICE Wien**")
        self.assertEqual(f["phrase_raw"], "Pick LOFFICE Wien")
        self.assertFalse(f["phrase_differs"])
        f = R.phrase_raw_fields("Pick Spaces", [0, 5], "Fazit")
        self.assertFalse(f["phrase_differs_markdown_only"])
        self.assertIsNone(R.phrase_raw_fields("x", [5, 99], "short")["phrase_raw"])


@unittest.skipUnless(all((DATA / "measurements" / m).exists() for m in MIDS), "saved measurements not present")
class TestSavedFacts(unittest.TestCase):
    def test_every_stored_span_matches_its_phrase_up_to_markdown_marks(self):
        st = Store(DATA)
        for mid in MIDS:
            facts = json.loads(st.path(mid, "facts.json").read_text())["facts"]
            raw = {a["answer_id"]: a.get("raw_text") or "" for a in st.iter_answers(mid)}
            self.assertTrue(facts)
            for f in facts:
                sl = raw[f["answer_id"]][f["span"][0]:f["span"][1]]
                self.assertEqual(R.md_normal(sl), R.md_normal(f["phrase"]), f["fact_id"])

    def test_report_fact_rows_carry_phrase_raw(self):
        st = Store(DATA)
        rep = R.build_report(st, "m-loffice-at-20261213-140015", write=False)
        rows = rep["full"]["fact_rows"]
        self.assertEqual(len(rows), 353)
        self.assertTrue(all(r["phrase_raw"] is not None for r in rows))
        self.assertTrue(all(r["phrase_differs_markdown_only"] for r in rows if r["phrase_differs"]))
        s = rep["full"]["facts_summary"]["phrase_raw"]
        self.assertEqual(s["facts"], 353)
        self.assertEqual(s["slice_differs"], s["differs_markdown_only"])
        cp = rep["full"]["metrics"]["verifiable"]["click_path"]
        self.assertTrue(cp and all("phrase_raw" in c for c in cp if "span" in c))


if __name__ == "__main__":
    unittest.main()
