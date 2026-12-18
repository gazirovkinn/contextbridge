"""B3: evidence base conversion and loading, keyword and tracker readers. No network."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from geolab import evidence, schemas
from geolab.sources import apify, keywords, trackers

FIX = Path(__file__).parent / "fixtures" / "b3"


class Conversion(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.out = Path(self.tmp.name) / "eb.json"
        self.n = evidence.convert_csv(FIX / "otterly_list_extract.csv", self.out)
        self.items = json.loads(self.out.read_text())
        self.by = {it["id"]: it for it in self.items}

    def tearDown(self):
        self.tmp.cleanup()

    def test_rows_and_shape(self):
        self.assertEqual(self.n, 12)  # empty placeholder row (#133) skipped, unnumbered row kept
        self.assertEqual(schemas.validate("evidence_base", self.items), [])
        for it in self.items:
            for k in ("id", "tactic", "type", "difficulty", "status", "hypothesis", "result", "verdict", "url"):
                self.assertIn(k, it)

    def test_multiline_cell(self):
        self.assertIn("Listicle mentions strongly correlate", self.by["otterly-7"]["result"])

    def test_researcher_not_carried(self):
        self.assertNotIn("Some Person", self.out.read_text())

    def test_verdict_rule_and_override(self):
        v = {k: it["verdict"] for k, it in self.by.items()}
        self.assertEqual(v["otterly-1"], "does_not_work")
        self.assertEqual(v["otterly-7"], "works")
        self.assertEqual(v["otterly-8"], "mixed")
        self.assertEqual(v["otterly-26"], "unknown")
        self.assertEqual(v["otterly-32"], "unknown")
        self.assertEqual(v["otterly-37"], "mixed")
        self.assertEqual(v["otterly-39"], "mixed")
        self.assertEqual(v["otterly-45"], "pending")
        self.assertEqual(v["otterly-84"], "pending")
        self.assertEqual(v["otterly-125"], "unknown")  # archived
        # override: rule says mixed ("only"), hand correction says works, with a reason
        self.assertEqual(self.by["otterly-5"]["verdict_rule"], "mixed")
        self.assertEqual(self.by["otterly-5"]["verdict"], "works")
        self.assertTrue(self.by["otterly-5"]["verdict_override_reason"])
        self.assertTrue(any(k.startswith("otterly-row") for k in self.by))

    def test_overrides_have_reasons(self):
        for n, (v, reason) in evidence.OVERRIDES.items():
            self.assertIn(v, evidence.VERDICTS)
            self.assertGreater(len(reason), 20)


class Loading(unittest.TestCase):
    def test_committed_local_base(self):
        items = evidence.load_evidence(evidence.LOCAL_PATH)
        self.assertGreaterEqual(len(items), 130)
        counts = evidence.verdict_counts(items)
        self.assertEqual(sum(counts.values()), len(items))
        self.assertEqual(evidence.by_number(items)[1]["verdict"], "does_not_work")

    def test_prefers_r3_when_valid_else_local(self):
        with tempfile.TemporaryDirectory() as d:
            r3 = Path(d) / "r3.json"
            local = Path(d) / "local.json"
            local.write_text(json.dumps([{"id": "otterly-1", "tactic": "t", "verdict": "works", "url": "u"}]))
            r3.write_text(json.dumps([{"id": "otterly-exp-001", "tactic": "t", "verdict": "running", "url": None}]))
            with mock.patch.object(evidence, "R3_PATH", r3), mock.patch.object(evidence, "LOCAL_PATH", local):
                items = evidence.load_evidence()
                self.assertEqual(items[0]["id"], "otterly-exp-001")
                self.assertEqual(items[0]["verdict"], "pending")  # 'running' normalised
                self.assertEqual(items[0]["url"], "")
                self.assertEqual(items[0]["number"], 1)
                r3.write_text(json.dumps({"not": "a list"}))
                self.assertEqual(evidence.load_evidence()[0]["id"], "otterly-1")
                r3.write_text(json.dumps([{"id": "x", "tactic": "t", "verdict": "great", "url": ""}]))
                self.assertEqual(evidence.load_evidence()[0]["id"], "otterly-1")

    def test_number_of_both_id_schemes(self):
        self.assertEqual(evidence.number_of("otterly-exp-007"), 7)
        self.assertEqual(evidence.number_of("otterly-7"), 7)
        self.assertIsNone(evidence.number_of("otterly-lecture-01"))


class Keywords(unittest.TestCase):
    def test_fixture(self):
        src = keywords.get_source("fixture")
        qs = src.questions("coworking space", "Vienna")
        self.assertEqual(qs[0]["text"], "coworking wien tagespass")
        self.assertTrue(all("coworking" in q["text"] for q in qs))

    def test_ahrefs_utf16_tab(self):
        src = keywords.get_source("ahrefs", FIX / "ahrefs_export.csv")
        self.assertEqual(src.name, "ahrefs")
        qs = src.questions("coworking", "Vienna")
        self.assertEqual([(q["text"], q["volume"]) for q in qs], [("coworking wien", 1300.0), ("coworking day pass vienna", 170.0)])
        self.assertEqual(keywords._num("2.5K"), 2500.0)

    def test_semrush_semicolon(self):
        src = keywords.get_source("semrush", FIX / "semrush_export.csv")
        qs = src.questions("coworking", "Vienna", questions_only=True)
        self.assertEqual([q["text"] for q in qs], ["wo coworking wien günstig"])
        self.assertEqual(qs[0]["intent"], "Informational")

    def test_assumed_columns_marked(self):
        for k in ("ahrefs", "semrush"):
            self.assertEqual(keywords.ASSUMED_COLUMNS[k]["status"], "not verified")
        with self.assertRaises(ValueError):
            keywords.get_source("ahrefs")

    def test_jobs_weights_from_keywords(self):
        from geolab.jtbd import derive_jobs
        offer = {"name": "W", "category": "coworking space", "category_key": "coworking", "market": {"city": "Vienna"}}
        j = derive_jobs(offer, keyword_source=keywords.get_source("fixture"))
        self.assertEqual(j["keyword_source"], "fixture")
        self.assertAlmostEqual(sum(i["weight"] for i in j["intents"]), 1.0, places=2)
        w = {i["id"]: i["weight"] for i in j["intents"]}
        self.assertGreater(w["i1"], w["i3"])
        self.assertTrue(all(i["weight_source"] == "keywords" for i in j["intents"]))


class Trackers(unittest.TestCase):
    def test_otterly(self):
        out = trackers.import_export(FIX / "otterly_export.csv", "otterly", "m-test")
        a = out["answers"]
        self.assertEqual(len(a), 4)
        for x in a:
            self.assertEqual(schemas.validate("answer", x), [])
        self.assertEqual([x["answer_id"] for x in a[:3]], ["a-chatgpt-p01-r1", "a-chatgpt-p01-r2", "a-perplexity-p01-r1"])
        self.assertEqual(len(a[0]["citations"]), 2)
        self.assertFalse(a[2]["ok"])
        self.assertEqual(a[3]["engine"], "google-aio")
        self.assertEqual(len(a[3]["citations"]), 2)
        self.assertEqual(out["columns"]["status"], "not verified")

    def test_rankscale(self):
        out = trackers.import_export(FIX / "rankscale_export.csv", "rankscale")
        self.assertEqual([x["answer_id"] for x in out["answers"]], ["a-gemini-p01-r1", "a-gemini-p01-r2"])

    def test_apify_stub(self):
        with self.assertRaises(apify.ApifyNotConfigured):
            apify.fetch("https://x.example/")
        f = apify.make_fetch([{"url": "https://x.example/", "text": "<p>hi</p>"}])
        self.assertEqual(f("https://x.example")["status"], 200)
        self.assertEqual(f("https://y.example/")["status"], 404)


if __name__ == "__main__":
    unittest.main()
