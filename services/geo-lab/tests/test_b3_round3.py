"""C3 (B3 round 3): prompt axes, declared aliases/look-alikes, identity gap and recommendation, experiments with
defects, treated/control prompts, power and the signal/noise/underpowered vocabulary. No network, no model."""
import copy
import json
import tempfile
import unittest
from pathlib import Path

from geolab import evidence, schemas
from geolab.experiments import NEW_VERDICTS, Registry
from geolab.gaps import find_gaps, identity_gaps
from geolab.prompts import AXES, check_prompt, extend_non_branded, plan_axis_slots
from geolab.recognise import apply_declared, recognise_offer
from geolab.recommend import recommend
from tests.test_b3_gaps_recommend_lab import ENGINES, JOBS, OFFER, PROMPTS, build

ROOT = Path(__file__).resolve().parent.parent
SAII = ROOT / "data" / "drafts" / "saii"


def with_identity():
    """The synthetic measurement plus C2's identity keys (fixture: shape as announced in file 13)."""
    answers, parsed, metrics, readiness = build()
    pb = {p["answer_id"]: p for p in parsed}
    for aid in ("a-gemini-p01-r1", "a-gemini-p01-r2"):
        pb[aid]["identity"] = "fused_with_lookalike"
        pb[aid]["identity_evidence"] = [{"lookalike": "Vienna AI Society", "quote": "NAIC, also known as Vienna AI Society"}]
        pb[aid]["cited_urls"] = ["https://clubs.uni.example/student-clubs", "https://vienna-ai-society.example/"]
    for aid in ("a-claude-cli-p02-r1",):
        pb[aid]["identity"] = "lookalike_only"
        pb[aid]["cited_urls"] = ["https://clubs.uni.example/student-clubs"]
    for p in parsed:
        p.setdefault("identity", "none")
    nb = metrics["overall"]["mention_rate"]["den_ids"]
    gem_named = [a for a in nb if "-gemini-" in a and pb[a]["offer_mentioned"]]
    cl = [a for a in nb if "-claude-cli-" in a]
    metrics["by_engine"]["gemini"]["identity_fusion_rate"] = {"value": 1.0, "n": 2, "num_ids": gem_named, "den_ids": gem_named}
    metrics["by_engine"]["claude-cli"]["lookalike_only_rate"] = {"value": 0.25, "n": 4, "num_ids": ["a-claude-cli-p02-r1"],
                                                                 "den_ids": cl}
    metrics["by_engine"]["claude-cli"]["identity_fusion_rate"] = {"value": 0.0, "n": 0, "num_ids": [], "den_ids": []}
    return answers, parsed, metrics, readiness


class PromptAxes(unittest.TestCase):
    def setUp(self):
        self.offer = json.loads((SAII / "offer.json").read_text(encoding="utf-8"))
        self.jobs = json.loads((SAII / "jobs.json").read_text(encoding="utf-8"))
        self.prompts = json.loads((SAII / "prompts.json").read_text(encoding="utf-8"))

    def test_plan_spreads_languages_and_axes(self):
        slots = plan_axis_slots(self.jobs, 5)
        self.assertEqual(len(slots), 20)
        self.assertEqual(sum(1 for s in slots if s[1] == "en"), 10)
        self.assertEqual({s[2] for s in slots}, set(AXES))

    def test_extend_with_axes_template_fallback(self):
        out = extend_non_branded(self.offer, self.jobs, self.prompts, n_per_intent=2, llm=None)
        new = [p for p in out["prompts"] if p["id"] not in {q["id"] for q in self.prompts["prompts"]}]
        self.assertEqual(len(new), 8)
        self.assertEqual(new[0]["id"], "p17")
        for p in new:
            self.assertIn(p["axis"], AXES)
            self.assertTrue(p.get("paraphrase_of") or p.get("job_id"), p)
        # old call shape (2-tuples) still works and adds no axis
        old = extend_non_branded(self.offer, self.jobs, self.prompts, [("i1", "de")], llm=None)
        self.assertNotIn("axis", old["prompts"][-1])

    def test_extend_with_axes_model(self):
        def llm(purpose, prompt, schema=""):
            self.assertIn("paraphrase = same intent", prompt)
            return {"prompts": [{"intent_id": "i1", "language": "en", "axis": "persona", "job_id": "j1",
                                 "text": "I'm a first-year student. Which AI clubs for students in Vienna are free to join?",
                                 "constraints": ["budget: free"]}]}
        out = extend_non_branded(self.offer, self.jobs, self.prompts, [("i1", "en", "persona")], llm=llm)
        p = out["prompts"][-1]
        self.assertEqual((p["axis"], p["job_id"], p["source"]), ("persona", "j1", "llm"))

    def test_extension_draft(self):
        ext = json.loads((SAII / "prompts_extension.json").read_text(encoding="utf-8"))
        ps = ext["prompts"]
        self.assertEqual(len(ps), 20)
        self.assertEqual([p["id"] for p in ps], [f"p{i}" for i in range(17, 37)])
        self.assertEqual(sum(p["language"] == "en" for p in ps), 10)
        for iid in ("i1", "i2", "i3", "i4"):
            self.assertEqual(sum(p["intent_id"] == iid for p in ps), 5)
        base_keys = set(self.prompts["prompts"][0])
        old_ids = {p["id"] for p in self.prompts["prompts"]}
        for p in ps:
            self.assertTrue(base_keys <= set(p), p["id"])
            self.assertEqual(p["family"], "non_branded")
            self.assertIn(p["axis"], AXES)
            self.assertTrue(p.get("paraphrase_of") in old_ids or p.get("job_id"), p["id"])
            self.assertEqual(check_prompt(p, self.offer, self.prompts.get("competitors_used")), [], p["id"])
            for w in ("saii", "level test", "roadmap", "festsaal", "talks"):
                self.assertNotIn(w, p["text"].lower(), p["id"])
        self.assertTrue((SAII / "EXT_READY").exists())


class Declared(unittest.TestCase):
    def test_apply_declared(self):
        o = apply_declared({"name": "X", "aliases": ["X", "Look Alike"]},
                           {"aliases": ["X Long Name"], "lookalikes": ["Look Alike"], "aliases_source": "meeting"})
        self.assertEqual(o["aliases"], ["X", "X Long Name"])
        self.assertEqual(o["lookalikes"], ["Look Alike"])
        self.assertEqual(o["aliases_source"], "meeting")
        self.assertIs(apply_declared({"a": 1}, None)["a"], 1)

    def test_recognise_never_guesses_lookalikes(self):
        html = "<html lang='en'><head><title>Club</title></head><body><h1>Club</h1><p>The AI club in Vienna.</p></body></html>"

        def fetch(url, timeout=15):
            return {"status": 200, "final_url": url, "text": html}
        o = recognise_offer("https://club.example/", fetch=fetch)
        self.assertNotIn("lookalikes", o)
        o2 = recognise_offer("https://club.example/", fetch=fetch, declared={"lookalikes": ["Other Club"]})
        self.assertEqual(o2["lookalikes"], ["Other Club"])

    def test_saii_offer_draft(self):
        o = json.loads((SAII / "offer.json").read_text(encoding="utf-8"))
        self.assertIn("Solutions for AI Integration", o["aliases"])
        self.assertIn("team meeting 12.12", o["aliases_source"])
        self.assertEqual(o["lookalikes"], ["AI Society Vienna", "AI Society Vienna Tech", "aisocietyvienna.tech"])
        self.assertIn("declared by the team", o["lookalikes_source"])


class SameSourceNumbers(unittest.TestCase):
    """File 10: gap numbers and ids come from the Metric; one denominator for citations, named in the text."""

    def test_visibility_uses_metric_ids_not_a_recount(self):
        a, p, m, r = build()
        alias_aid = "a-claude-cli-p01-r1"  # the parser counted it (alias); our own text match would not
        m["overall"]["mention_rate"]["num_ids"].append(alias_aid)
        gaps = find_gaps(OFFER, a, p, {}, m, r, fetch=False, jobs=JOBS, prompts=PROMPTS)
        g = gaps[0]
        self.assertIn("назван в 3 из 8", g["finding"])
        self.assertIn(alias_aid, g["num_ids"])
        self.assertEqual(sorted(g["answer_ids"]), sorted(m["overall"]["mention_rate"]["den_ids"]))

    def test_source_denominator_is_the_metrics_scope(self):
        a, p, m, r = build()
        gaps = find_gaps(OFFER, a, p, {}, m, r, fetch=False, jobs=JOBS, prompts=PROMPTS)
        src = [g for g in gaps if g["kind"] == "source"]
        self.assertTrue(src)
        for g in src:
            self.assertIn("из 8 ответов на вопросы без бренда", g["finding"])
            self.assertEqual(g["source"]["denominator"], 8)
        recs = recommend(gaps, r, m, evidence.load_evidence(), offer=OFFER, max_items=20)
        for rec in recs:
            for dp in rec["data_points"]:
                self.assertNotIn("из 16", dp)


class Identity(unittest.TestCase):
    def test_no_keys_no_gap(self):
        a, p, m, r = build()
        self.assertEqual(identity_gaps(OFFER, m, {x["answer_id"]: x for x in a}, {x["answer_id"]: x for x in p}), [])
        gaps = find_gaps(OFFER, a, p, {}, m, r, fetch=False, jobs=JOBS, prompts=PROMPTS)
        self.assertFalse([g for g in gaps if g["kind"] == "identity"])

    def test_gap_and_recommendation(self):
        a, p, m, r = with_identity()
        gaps = find_gaps(OFFER, a, p, {}, m, r, fetch=False, jobs=JOBS, prompts=PROMPTS)
        self.assertEqual(schemas.validate("gaps", gaps), [])
        g = next(g for g in gaps if g["kind"] == "identity")
        self.assertEqual(g["severity"], "high")
        self.assertIn("Gemini называет «NAIC» и «Vienna AI Society» одной организацией в 2 из 2 ответов, где «NAIC» назван",
                      g["finding"])
        # D3b: identity = fusion only; "only the look-alike is named" is a competitor's win (own gap kind)
        self.assertNotIn("называет только", g["finding"])
        self.assertIn("clubs.uni.example/student-clubs (в 2 из 2)", g["finding"])
        self.assertEqual(sorted(g["answer_ids"]), ["a-gemini-p01-r1", "a-gemini-p01-r2"])
        self.assertIn("https://clubs.uni.example/student-clubs", g["evidence_urls"])
        ci = next(x for x in gaps if x["kind"] == "competitor_instead")
        self.assertIn("Claude: в 1 из 4 ответов на вопросы без бренда назван", ci["finding"])
        self.assertIn("победа конкурента, а не путаница", ci["finding"])
        self.assertEqual(ci["answer_ids"], ["a-claude-cli-p02-r1"])
        recs = recommend(gaps, r, m, evidence.load_evidence(), offer=OFFER, max_items=20)
        rec = next(x for x in recs if x["tactic_key"] == "identity_disambiguation")
        self.assertEqual(rec["kind"], "test")
        self.assertEqual(sorted(rec["applies_to_engines"]), ["gemini"])
        self.assertEqual(rec["engines"], rec["applies_to_engines"])
        self.assertIn("ни один опубликованный эксперимент не проверял", rec["why"])
        # FIX1 (14.12): no schema step any more: its own experiment (№8) saw Gemini citations fall after markup
        self.assertNotIn("alternateName", rec["action"])
        self.assertIn("Разметку schema.org здесь не предлагаем", rec["why"])
        self.assertIn(g["id"], rec["gap_ids"])

    def test_low_rates_medium(self):
        a, p, m, r = with_identity()
        m["by_engine"]["gemini"]["identity_fusion_rate"] = {"value": 0.1, "n": 10, "num_ids": ["a-gemini-p01-r1"],
                                                            "den_ids": [f"x{i}" for i in range(10)]}
        m["by_engine"]["claude-cli"]["lookalike_only_rate"]["value"] = 0.2
        g = identity_gaps(OFFER, m, {x["answer_id"]: x for x in a}, {x["answer_id"]: x for x in p})[0]
        self.assertEqual(g["severity"], "medium")


class Recommendations(unittest.TestCase):
    def test_no_promised_number_and_engines_named(self):
        a, p, m, r = build()
        gaps = find_gaps(OFFER, a, p, {}, m, r, fetch=False, jobs=JOBS, prompts=PROMPTS)
        recs = recommend(gaps, r, m, evidence.load_evidence(), offer=OFFER, max_items=20)
        self.assertEqual({x["kind"] for x in recs} >= {"do", "test", "dont"}, True)
        for x in recs:
            self.assertNotIn("40%", x["expected_effect"])
            self.assertNotIn("611", x["expected_effect"])
            self.assertTrue(x["applies_to_engines"] or x["not_for_engines"], x["tactic_key"])
            self.assertIn("уровень доказательности", x["why"])
            for ev in x["evidence"]:
                self.assertIn(ev["evidence_level"], ("high", "medium", "low"))
                self.assertTrue(ev["evidence_setting"])


class Experiments(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.calls = []

        def power(cells, effect):
            self.calls.append((len(cells), effect))
            n = sum(len(c["outcomes"]) for c in cells)
            return {"runs_needed_per_side": 120, "runs_available": n, "mde": 0.31, "effect": effect,
                    "verdict": "powered" if n >= 120 else "underpowered"}
        self.power = power

    def tearDown(self):
        self.tmp.cleanup()

    def _mi(self, a, p, m):
        prompts = [dict(x) for x in PROMPTS]
        return {"answers": a, "parsed_list": p, "prompts": prompts, "metrics": m,
                "jobs": {"intents": [{"id": "i1", "name": "Find a club or community"},
                                     {"id": "i2", "name": "Learn AI hands-on"}, {"id": "i3", "name": "Join"}]}}

    def test_defects_first_identity_third_power_and_groups(self):
        a, p, m, r = with_identity()
        gaps = find_gaps(OFFER, a, p, {}, m, r, fetch=False, jobs=JOBS, prompts=PROMPTS)
        ev = evidence.load_evidence()
        recs = recommend(gaps, r, m, ev, offer=OFFER)
        defects = json.loads((SAII / "defects.json").read_text(encoding="utf-8"))
        reg = Registry(Path(self.tmp.name) / "reg.json", mde=lambda c: 0.3, power=self.power)
        exps = reg.propose(OFFER, gaps, recs, self._mi(a, p, m), "m-before", evidence=ev, defects=defects)
        self.assertEqual(schemas.validate("registry", {"experiments": exps}), [])
        self.assertEqual(exps[0]["defect"]["key"], "agent_readiness_403_530")
        self.assertIn("не проверяли", exps[0]["defect"]["observed"])
        self.assertIn("200", exps[0]["defect"]["observed"])
        self.assertEqual(exps[1]["defect"]["key"], "learn_platform_not_indexed")
        self.assertEqual(exps[2]["metric"], "identity_fusion_rate")
        self.assertEqual(exps[2]["secondary_metrics"], ["lookalike_only_rate"])
        self.assertTrue(any("A/A" in e["title"] for e in exps))
        site = exps[0]
        self.assertEqual(sorted(site["treated_prompt_ids"]), ["p01", "p02"])
        self.assertEqual(site["control_prompt_ids"], [])
        learn = exps[1]
        self.assertEqual(learn["treated_prompt_ids"], ["p02"])
        self.assertEqual(learn["control_prompt_ids"], ["p01"])
        ident = exps[2]
        self.assertEqual(ident["treated_prompt_ids"], ["p01"])
        self.assertIn("identity cells", ident["power"]["computed"])
        for e in exps:
            self.assertEqual(e["before"]["measurement_id"], "m-before")
            self.assertEqual(e["power"]["verdict"], "underpowered")
            self.assertTrue(e["power"]["text"].startswith("underpowered: needs 120 runs per side, has "))

    def test_saii_defects_file_loaded_by_domain(self):
        a, p, m, r = build()
        saii = dict(OFFER, domain="saii.at", url="https://saii.at/", name="SAII")
        reg = Registry(Path(self.tmp.name) / "r2.json", mde=lambda c: 0.3, power=self.power)
        exps = reg.propose(saii, [], [], self._mi(a, p, m), "m-x", evidence=evidence.load_evidence())
        self.assertEqual([e.get("defect", {}).get("key") for e in exps[:2]],
                         ["agent_readiness_403_530", "learn_platform_not_indexed"])
        self.assertIn("identity", exps[2]["title"])  # look-alikes from defects.json
        other = Registry(Path(self.tmp.name) / "r3.json", mde=lambda c: 0.3, power=self.power)
        self.assertFalse(any("defect" in e for e in other.propose(OFFER, [], [], self._mi(a, p, m), "m-x",
                                                                   evidence=evidence.load_evidence())))

    def test_followup_vocabulary_with_control(self):
        a, p, m, r = build()
        reg = Registry(Path(self.tmp.name) / "r4.json", mde=lambda c: 0.3, power=self.power)
        exps = reg.propose(OFFER, [], [], self._mi(a, p, m), "m-x", evidence=evidence.load_evidence())
        cmp = {"diff": 0.3, "ci95": [0.1, 0.5], "verdict": "signal", "verdict_reason": "ok",
               "control_prompts": {"diff": 0.05}, "control": {"diff": 0.02, "followup": 1.0}}
        e = reg.record_followup(exps[0]["id"], "m-after", cmp)
        self.assertEqual(e["verdict"], "signal")
        self.assertIn("контрольные промпты +0.050", e["verdict_text"])
        self.assertIn("конкуренты +0.020", e["verdict_text"])
        e2 = reg.record_followup(exps[1]["id"], "m-after", {"diff": 0.02, "ci95": [-0.1, 0.14], "n_prompts": 8,
                                                            "control": {"diff": 0.04}})
        self.assertIn(e2["verdict"], NEW_VERDICTS)
        self.assertNotEqual(e2["verdict"], "signal")


if __name__ == "__main__":
    unittest.main()


class CitedUrls(unittest.TestCase):
    def test_bot_block_is_not_dead_and_section_redirect_is_away(self):
        from geolab.gaps import check_cited_urls
        pages = {"https://a.example/x/1": {"status": 403, "final_url": "https://a.example/x/1", "text": ""},
                 "https://b.example/seminar/27/": {"status": 200, "final_url": "https://b.example/kurse/", "text": "<p>Kurse</p>"},
                 "https://c.example/gone": {"status": 404, "final_url": "https://c.example/gone", "text": ""},
                 "https://d.example/p": {"status": 0, "final_url": "https://d.example/p", "text": "",
                                         "error": "robots_disallowed: /p"}}
        src = [{"domain": u.split("/")[2], "count": 3, "urls": [u]} for u in pages]
        chk = check_cited_urls(src, fetch=lambda u, timeout=15: pages[u], max_urls=10, offer=OFFER)
        st = {r["url"]: r["state"] for r in chk["urls"]}
        self.assertEqual(st["https://a.example/x/1"], "not_checked")
        self.assertEqual(st["https://b.example/seminar/27/"], "redirected_away")
        self.assertEqual(st["https://c.example/gone"], "dead")
        self.assertEqual(st["https://d.example/p"], "not_checked")
        why = {r["url"]: r["reason_ru"] for r in chk["urls"]}
        self.assertIn("HTTP 403", why["https://a.example/x/1"])
        self.assertIn("robots.txt", why["https://d.example/p"])


class Reconcile(unittest.TestCase):
    FIX = ROOT / "tests" / "fixtures" / "b3"

    def test_rates_fixture(self):
        from geolab.sources.trackers import reconcile
        fx = json.loads((self.FIX / "tracker_rates_fixture.json").read_text(encoding="utf-8"))
        self.assertIn("FIXTURE", fx["_label"])
        ours = {"by_engine": {"claude-cli": {"mention_rate": {"value": 0.25, "ci95": [0.1, 0.5], "n": 24}},
                              "gemini": {"mention_rate": {"value": 0.4, "ci95": [0.2, 0.6], "n": 24}}}}
        out = reconcile(ours, fx["rates"], OFFER, tracker=fx["tracker"], label=fx["_label"])
        rows = {r["engine"]: r for r in out["rows"]}
        self.assertTrue(rows["gemini"]["tracker_inside_our_interval"])
        self.assertAlmostEqual(rows["gemini"]["diff"], -0.05)
        self.assertFalse(rows["claude"]["tracker_inside_our_interval"])
        self.assertIsNone(rows["chatgpt"]["ours"])
        self.assertEqual(out["summary"], {"engines_compared": 2, "inside": 1, "outside": 1})
        self.assertIn("FIXTURE", out["label"])

    def test_answers_from_export_fixture(self):
        from geolab.sources.trackers import import_export, reconcile
        imp = import_export(self.FIX / "otterly_export.csv", "otterly")
        offer = {"name": "Werkbank Coworking", "aliases": ["Werkbank"], "domain": "werkbank.example"}
        ours = {"by_engine": {"openai": {"mention_rate": {"value": 0.5, "ci95": [0.2, 0.8], "n": 10}}}}
        out = reconcile(ours, imp, offer, label="fixture")
        row = next(r for r in out["rows"] if r["engine"] == "chatgpt")
        self.assertIsNotNone(row["tracker"])
        self.assertIn("тем же правилом", out["how_tracker_rate"])
