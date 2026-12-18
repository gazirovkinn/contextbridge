"""B3: jobs-to-be-done and buyer prompts, rules and fake-model paths. No model calls."""
import unittest

from geolab import schemas
from geolab.jtbd import LEVELS, derive_jobs
from geolab.prompts import check_prompt, contains_term, generate_prompts

CLUB = {"name": "NAIC", "domain": "naic.example", "aliases": ["NAIC", "naic", "Neural AI Club Vienna"],
        "category": "student AI club", "category_key": "student_club", "topic": "AI",
        "market": {"city": "Vienna", "country": "AT", "segment": "students"}, "languages": ["en", "de"]}
COWORK = {"name": "Werkbank Coworking", "domain": "werkbank.example", "aliases": ["Werkbank Coworking", "werkbank", "Werkbank"],
          "category": "coworking space", "category_key": "coworking", "market": {"city": "Vienna", "country": "AT"},
          "languages": ["de", "en"]}


class Jobs(unittest.TestCase):
    def test_rules_shape(self):
        for offer in (CLUB, COWORK, {"name": "X", "category": "bakery", "market": {"city": "Graz"}}):
            j = derive_jobs(offer)
            self.assertEqual(schemas.validate("jobs", j), [])
            self.assertEqual([x["level"] for x in j["jobs"]], list(LEVELS))
            self.assertIn(len(j["intents"]), (3, 4))
            self.assertAlmostEqual(sum(i["weight"] for i in j["intents"]), 1.0, places=2)
            for job in j["jobs"]:
                self.assertTrue(job["statement"].startswith("When "))
                self.assertIn(job["journey_stage"], ("awareness", "consideration", "decision"))
                kinds = {c.split(":")[0] for c in job["constraints"]}
                self.assertEqual(kinds, {"budget", "features", "time", "place"})
                self.assertTrue(job["alternatives"]["direct"] and job["alternatives"]["indirect"])
                self.assertNotIn("{", job["statement"])
            ids = {x["id"] for x in j["jobs"]}
            for it in j["intents"]:
                self.assertTrue(set(it["job_ids"]) <= ids)

    def test_city_in_statements(self):
        j = derive_jobs(COWORK)
        self.assertIn("Vienna", j["jobs"][1]["statement"])

    def test_llm_one_call_and_validation(self):
        calls = []

        def llm(purpose, prompt, schema_hint=""):
            calls.append(purpose)
            return {"jobs": [{"level": l, "statement": f"When x {l}, I want y, so I can z.", "situation": "s",
                              "constraints": ["Budget: 20 EUR", "features: wifi", "time: today", "place: Vienna 7th district"],
                              "journey_stage": "consideration", "alternatives": {"direct": ["other spaces"], "indirect": ["café"]}}
                             for l in LEVELS],
                    "intents": [{"name": "a", "description": "d", "job_levels": ["core"], "journey_stage": "decision"},
                                {"name": "b", "description": "d", "job_levels": ["big", "small"]},
                                {"name": "c", "description": "d", "job_levels": ["micro"], "journey_stage": "nonsense"}]}
        j = derive_jobs(COWORK, llm=llm)
        self.assertEqual(calls, ["jobs"])
        self.assertEqual(j["derived_by"], "llm")
        self.assertEqual(schemas.validate("jobs", j), [])
        self.assertEqual(j["jobs"][0]["constraints"][0], "budget: 20 EUR")
        self.assertEqual(j["intents"][1]["job_ids"], ["j1", "j3"])
        self.assertEqual(j["intents"][2]["journey_stage"], "consideration")

    def test_llm_as_module_like_object(self):
        """geolab.pipeline passes the module geolab.llm; its call_json is used."""
        import types
        mod = types.ModuleType("fake_llm")
        mod.calls = []
        mod.call_json = lambda purpose, prompt, schema_hint="": mod.calls.append(purpose) or {"jobs": []}
        derive_jobs(CLUB, llm=mod)
        self.assertEqual(mod.calls, ["jobs"])

    def test_llm_garbage_falls_back(self):
        j = derive_jobs(CLUB, llm=lambda p, q, s="": {"jobs": []})
        self.assertEqual(j["derived_by"], "rules")
        self.assertIn("llm_error", j)


class Prompts(unittest.TestCase):
    def test_rules_counts_and_rules(self):
        for offer, n in ((CLUB, (8, 2, 2)), (COWORK, (6, 1, 1))):
            jobs = derive_jobs(offer)
            p = generate_prompts(offer, jobs, n_non_branded=n[0], n_comparison=n[1], n_probe=n[2])
            self.assertEqual(schemas.validate("prompts", p), [])
            fam = [x["family"] for x in p["prompts"]]
            self.assertEqual((fam.count("non_branded"), fam.count("comparison"), fam.count("brand_probe")), n)
            nb = [x for x in p["prompts"] if x["family"] == "non_branded"]
            langs = [x["language"] for x in nb]
            self.assertEqual(langs.count("de"), n[0] // 2)
            self.assertEqual(langs.count("en"), n[0] // 2)
            self.assertEqual(p["problems"], {})
            for x in nb:
                self.assertTrue(contains_term(x["text"], "Wien") or contains_term(x["text"], "Vienna"))
                for t in offer["aliases"]:
                    self.assertFalse(contains_term(x["text"], t), x["text"])
                self.assertTrue(x["constraints"])
            self.assertEqual(len({x["text"] for x in p["prompts"]}), len(p["prompts"]))
            self.assertEqual([x["id"] for x in p["prompts"]], [f"p{i:02d}" for i in range(1, len(p["prompts"]) + 1)])
            # varied length
            lengths = [len(x["text"].split()) for x in nb]
            self.assertGreaterEqual(max(lengths) - min(lengths), 8)

    def test_comparison_names_competitor(self):
        p = generate_prompts(COWORK, derive_jobs(COWORK), n_non_branded=2, n_comparison=2, n_probe=0,
                             competitors=["Impact Hub Vienna"])
        comp = [x for x in p["prompts"] if x["family"] == "comparison"]
        self.assertTrue(all(x["competitor"] == "Impact Hub Vienna" and "Impact Hub Vienna" in x["text"] for x in comp))
        self.assertTrue(all("Werkbank" in x["text"] for x in comp))

    def test_llm_bad_prompts_rejected_and_filled(self):
        jobs = derive_jobs(CLUB)

        def llm(purpose, prompt, schema_hint=""):
            self.assertIn("never name the offer", prompt)
            return {"competitors_proposed": ["Other AI Society"],
                    "prompts": [
                        {"family": "non_branded", "language": "en", "intent_id": "i1",
                         "text": "Is NAIC the best AI club in Vienna for students?", "constraints": ["features: x"]},
                        {"family": "non_branded", "language": "en", "intent_id": "i2",
                         "text": "Any free AI workshops for students in Vienna next week? I'm a beginner.", "constraints": ["budget: free"]},
                        {"family": "non_branded", "language": "de", "intent_id": "i9",
                         "text": "Gibt es in Graz einen KI-Club für Studierende?", "constraints": ["place: Graz"]},
                        {"family": "non_branded", "language": "de", "intent_id": "i3",
                         "text": "Ich suche in Wien eine Gruppe, wo man als Studentin KI-Projekte baut, am besten kostenlos.",
                         "constraints": ["budget: free"]},
                        {"family": "non_branded", "language": "en", "intent_id": "i1",
                         "text": "my email is me@x.com, AI club Vienna?", "constraints": ["x"]},
                        {"family": "comparison", "language": "en", "intent_id": "i2",
                         "text": "NAIC or Other AI Society: which is better for AI beginners in Vienna?", "competitor": "Other AI Society"},
                        {"family": "brand_probe", "language": "de", "intent_id": "i4",
                         "text": "Was ist NAIC in Wien und was kostet die Mitgliedschaft?"}]}
        p = generate_prompts(CLUB, jobs, llm=llm)
        texts = [x["text"] for x in p["prompts"]]
        self.assertEqual(len(p["prompts"]), 12)
        self.assertNotIn("Is NAIC the best AI club in Vienna for students?", texts)       # brand in non_branded
        self.assertFalse(any("Graz" in t for t in texts))                                 # wrong city
        self.assertFalse(any("@" in t for t in texts))                                    # personal data
        self.assertEqual(len(p["rejected"]), 3)
        self.assertEqual(p["competitors_used"], ["Other AI Society"])
        self.assertEqual(p["competitors_note"], "model-proposed, not verified")
        src = {x["text"]: x["source"] for x in p["prompts"]}
        self.assertEqual(src["Any free AI workshops for students in Vienna next week? I'm a beginner."], "llm")
        self.assertEqual(sum(1 for s in src.values() if s == "llm"), 4)
        comp = [x for x in p["prompts"] if x["family"] == "comparison"]
        self.assertTrue(any(x["competitor"] == "Other AI Society" for x in comp))
        self.assertEqual(p["problems"], {})

    def test_check_prompt(self):
        ok = {"family": "non_branded", "language": "de", "text": "Wo gibt es in Wien einen günstigen Coworking-Tagespass?",
              "constraints": ["budget: cheap"]}
        self.assertEqual(check_prompt(ok, COWORK), [])
        bad = dict(ok, text="Werkbank Coworking Tagespass")
        probs = check_prompt(bad, COWORK)
        self.assertTrue(any("city" in x for x in probs) and any("brand" in x for x in probs))
        lang = dict(ok, text="Where can I find a cheap coworking day pass in Vienna for one day with good wifi?")
        self.assertTrue(any("language" in x for x in check_prompt(lang, COWORK)))


if __name__ == "__main__":
    unittest.main()


class ExtendAndRetarget(unittest.TestCase):
    def setUp(self):
        from geolab.prompts import generate_prompts
        self.jobs = derive_jobs(CLUB)
        self.p = generate_prompts(CLUB, self.jobs, competitors=["Other AI Society"])

    def test_extend_keeps_existing_and_adds_after(self):
        from geolab.prompts import extend_non_branded
        before = [(x["id"], x["text"]) for x in self.p["prompts"]]

        def llm(purpose, prompt, schema_hint=""):
            self.assertEqual(purpose, "prompts-extend")
            return {"prompts": [
                {"intent_id": "i1", "language": "de", "text": "Gibt es in Wien eine KI-Gruppe für Studierende mit Treffen am Abend, gratis?",
                 "constraints": ["budget: free"]},
                {"intent_id": "i2", "language": "en", "text": "Is NAIC good for AI workshops in Vienna?", "constraints": ["x"]}]}
        out = extend_non_branded(CLUB, self.jobs, self.p, [("i1", "de"), ("i2", "en")], llm=llm)
        self.assertEqual([(x["id"], x["text"]) for x in out["prompts"][:len(before)]], before)
        new = out["prompts"][len(before):]
        self.assertEqual([x["id"] for x in new], ["p13", "p14"])
        self.assertEqual([(x["intent_id"], x["language"], x["source"]) for x in new],
                         [("i1", "de", "llm"), ("i2", "en", "template")])  # branded one rejected, template fills
        self.assertEqual(len(out["rejected"]), 1)
        self.assertEqual(out["problems"], {})
        self.assertEqual(len({x["id"] for x in out["prompts"]}), len(out["prompts"]))

    def test_retarget_comparison(self):
        from geolab.prompts import retarget_comparison
        out = retarget_comparison(self.p, "Vienna AI Society")
        comp = [x for x in out["prompts"] if x["family"] == "comparison"]
        self.assertTrue(comp)
        for x in comp:
            self.assertEqual(x["competitor"], "Vienna AI Society")
            self.assertEqual(x["competitor_original"], "Other AI Society")
            self.assertIn("Vienna AI Society", x["text"])
            self.assertNotIn("Other AI Society", x["text"])
        again = retarget_comparison(out, "Third Club")
        self.assertTrue(all(x["competitor_original"] == "Other AI Society" for x in again["prompts"] if x["family"] == "comparison"))
        self.assertEqual(self.p["prompts"][8]["competitor"], "Other AI Society")  # input not mutated
        nocomp = generate_prompts(CLUB, self.jobs)
        skipped = retarget_comparison(nocomp, "X Club")
        self.assertTrue(all(x.get("retarget_skipped") for x in skipped["prompts"] if x["family"] == "comparison"))
        rebuilt = retarget_comparison(nocomp["prompts"], "X Club", offer=CLUB)
        self.assertTrue(all("X Club" in x["text"] and "NAIC" in x["text"] for x in rebuilt if x["family"] == "comparison"))
