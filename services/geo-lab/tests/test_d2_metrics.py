"""D2 (13.12): roles, engine by intent, competitor instead vs fusion, statistics hygiene, entity keys and kinds,
funnel, question types, stability, presets. Regression tests from the expert probes (evals/_scratch_geo/
seed_cluster.py, intent_engine.py, aa_drift.py) run on the stored SAII measurement (read-only; skipped if absent)."""
import glob
import json
import os
import unittest
from pathlib import Path

os.environ.setdefault("GEOLAB_NO_LIVE", "1")

from geolab import entities, metrics, sampling, score, stats  # noqa: E402
from tests.test_b2_metrics_score import P_HALF, pipeline  # noqa: E402

GEO = Path(__file__).resolve().parent.parent
SAII = GEO / "data" / "measurements" / "m-saii-at-20261212-200050"
RERUN = GEO / "data" / "measurements" / "m-saii-at-holdout-rerun-20261213-010354"


def compute(mi, **kw):
    kw.setdefault("parser_accuracy", False)
    kw.setdefault("facts", False)
    return metrics.compute_metrics(mi["answers"], mi["parsed_list"], mi["prompts"], mi["jobs"], mi["offer"],
                                   mi["entities"], **kw)


def facts_for(mi, role_of):
    """facts.json in the DESIGN 12.5 shape: per_answer for every answer where the parser found the offer."""
    pa = {}
    for p in mi["parsed_list"]:
        if p.get("offer_mentioned"):
            role = role_of(p)
            pa[p["answer_id"]] = {"offer": {"mentioned": True, "role": role, "recommended": role == "recommended",
                                            "place": 1 if p.get("offer_position") == 1 else None,
                                            "fact_ids": [], "valid": True}}
    return {"version": 1, "measurement_id": "m-test", "extractor": {"model": "fixture"}, "offers": [],
            "answers_labelled": sorted(pa), "facts": [], "per_answer": pa}


class TestRoles(unittest.TestCase):
    def setUp(self):
        self.mi = pipeline(P_HALF, seed=3, reps=3)

    def test_no_facts_no_numbers(self):
        m = compute(self.mi)
        self.assertEqual(m["roles"]["source"], "none")
        self.assertNotIn("overall", m["roles"])

    def test_roles_shape_and_denominator(self):
        facts = facts_for(self.mi, lambda p: "recommended" if p["answer_id"].endswith("r1") else "past_or_not_applicable")
        m = compute(self.mi, facts=facts)
        r = m["roles"]
        self.assertEqual(r["source"], "facts.json")
        den = set(m["overall"]["mention_rate"]["den_ids"])
        for key in ("recommendation_rate", "listed_rate", "past_or_na_rate", "negative_rate", "first_place_rate_judged"):
            mt = r["overall"][key]
            self.assertEqual(set(mt["den_ids"]), den, key)  # all base non_branded answers
            self.assertTrue(set(mt["num_ids"]) <= den)
            self.assertIn("verdict", mt)
        rec = set(r["overall"]["recommendation_rate"]["num_ids"])
        self.assertTrue(rec and all(a.endswith("r1") for a in rec))
        self.assertEqual(rec | set(r["overall"]["past_or_na_rate"]["num_ids"]),
                         set(m["overall"]["mention_rate"]["num_ids"]))
        self.assertEqual(set(r["by_engine"]), {"claude-cli", "gemini"})
        self.assertIn("roles_by_engine", m["headline"])
        self.assertTrue(m["headline"]["first_place_source"].startswith("judged"))
        for e in r["by_engine"]:
            self.assertEqual(set(m["engine_by_intent"]["cells"][e]["i1"]), {"mention_rate", "recommendation_rate"})

    def test_disputed_answers_leave_the_denominator(self):
        facts = facts_for(self.mi, lambda p: "listed")
        bad = sorted(a for a in facts["per_answer"] if "-b01-" not in a and "-c01-" not in a)[0]
        facts["per_answer"][bad]["offer"]["valid"] = False
        m = compute(self.mi, facts=facts)
        mt = m["roles"]["overall"]["listed_rate"]
        self.assertNotIn(bad, mt["den_ids"])
        self.assertIn(bad, mt["excluded_ids"])
        self.assertEqual(m["roles"]["counts"]["disputed"], 1)

    def test_facts_read_from_measurement_folder(self):
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            facts = facts_for(self.mi, lambda p: "recommended")
            Path(d, "facts.json").write_text(json.dumps(facts), encoding="utf-8")
            m = compute(self.mi, facts=None, measurement_dir=d)
            self.assertEqual(m["roles"]["source"], "facts.json")


class TestEngineByIntent(unittest.TestCase):
    def test_opposite_profiles_are_distinguishable_inside_intents(self):
        # engine a names the offer only in i1, engine b only in i2: pooled difference ~0, inside intents large
        mi = pipeline({"p%02d" % i: 0.5 for i in range(1, 13)}, seed=1, reps=3, n_prompts=12)
        for p in mi["parsed_list"]:
            pid = p["answer_id"].split("-")[-2]
            intent = next(x["intent_id"] for x in mi["prompts"] if x["id"] == pid)
            eng = "claude-cli" if "-claude-cli-" in p["answer_id"] else "gemini"
            on = (eng == "claude-cli") == (intent == "i1")
            p["offer_mentioned"] = on
        m = compute(mi)
        d = {(x["intent_id"], x["metric"]): x for x in m["engine_by_intent"]["differences"]}
        self.assertEqual(d[("i1", "mention_rate")]["verdict"], "distinguishable")
        self.assertEqual(d[("i2", "mention_rate")]["verdict"], "distinguishable")
        pooled = d[("all", "mention_rate")]
        self.assertEqual(pooled["verdict"], "not_distinguishable")
        self.assertRegex(pooled["text"], r"^не различимо, наименьшая различимая разница \d+ п\.п\.$")
        self.assertIn("скрывает различия внутри намерений", m["engine_by_intent"]["summary"][0])
        ed = m["engine_difference"][0]
        self.assertEqual(ed["verdict"], "not_distinguishable")
        self.assertEqual(ed["verdict_legacy"], "noise")
        self.assertNotIn("noise", ed["verdict_reason"])
        self.assertTrue(ed["engine_by_intent_summary"])


class TestCompetitorInsteadAndIdentity(unittest.TestCase):
    def test_two_blocks(self):
        mi = pipeline(P_HALF, seed=2, reps=3)
        m = compute(mi)
        ci = m["competitor_instead"]
        self.assertLessEqual({"overall", "by_engine", "by_intent", "by_competitor", "n_competitors_counted",
                              "competitor_basis", "note"}, set(ci))   # P2 added also_named_unconfirmed, basis_code
        named = set(m["overall"]["mention_rate"]["num_ids"])
        self.assertFalse(named & set(ci["overall"]["num_ids"]))  # never an answer that names the offer
        self.assertIn("fusion_sources", m["identity"])
        self.assertIn("lookalike_only_rate", m["identity"]["overall"])  # deprecated alias kept
        self.assertIn("lookalike_only_rate", m["identity"]["deprecated"])

    def test_fusion_sources_counted(self):
        mi = pipeline(P_HALF, seed=2, reps=3)
        fused = [p for p in mi["parsed_list"] if p.get("offer_mentioned")][:2]
        for p in fused:
            p["identity"] = "fused_with_lookalike"
            p["cited_urls"] = ["https://clubs.example/list", "https://x.example/%s" % p["answer_id"]]
        m = compute(mi)
        top = m["identity"]["fusion_sources"][0]
        self.assertEqual((top["url"], top["count"]), ("https://clubs.example/list", 2))


class TestEntityKeysAndKinds(unittest.TestCase):
    def test_canon_never_generic(self):
        for name, want in (("AI Austria", "ai austria"), ("WU", "wu"), ("TU Wien", "tu"), ("ÖH", "oh"), ("EY", "ey"),
                           ("Impact Hub Vienna", "impact hub"), ("AI Society Vienna", "ai society")):
            self.assertEqual(entities.canon(name), want, name)
            self.assertFalse(entities.is_generic_key(entities.canon(name)), name)
        self.assertTrue(entities.is_generic_key(entities.canon("Tech")))
        self.assertTrue(entities.is_generic_key(entities.canon("Ort")))

    def test_build_entities_has_no_generic_key(self):
        parsed = [{"answer_id": "a1", "brands": [
            {"name_raw": n, "position": i + 1} for i, n in enumerate(
                ["AI Austria", "WU", "TU Wien", "ÖH", "EY", "Tech", "Ort", "SAII"])]}]
        ents = entities.build_entities(parsed, {"name": "SAII"})
        keys = [k for e in ents["entities"] for k in e["keys"]]
        self.assertFalse([k for k in keys if entities.is_generic_key(k)], keys)
        self.assertIn("ai austria", keys)
        names = {e["name"] for e in ents["entities"]}
        self.assertTrue({"AI Austria", "WU", "TU Wien", "ÖH", "EY"} <= names)
        kinds = {e["name"]: e.get("kind") for e in ents["entities"]}
        self.assertEqual(kinds["WU"], "institution")
        self.assertEqual(kinds["TU Wien"], "institution")
        self.assertEqual(kinds["AI Austria"], "organisation")

    def test_kinds(self):
        self.assertEqual(entities.entity_kind("TU Wien Robotics Club"), "organisation")
        self.assertEqual(entities.entity_kind({"name": "X", "kind": "institution"}), "institution")
        self.assertTrue(entities.comparable({"name": "Lumos"}, "organisation"))
        self.assertFalse(entities.comparable({"name": "TU Wien"}, "organisation"))

    def test_institutions_listed_separately(self):
        mi = pipeline(P_HALF, seed=2, reps=3)
        ents = json.loads(json.dumps(mi["entities"]))
        for e in ents["entities"]:
            if e["name"] == "Data Club":
                e["kind"] = "institution"
        mi["entities"] = ents
        m = compute(mi)
        self.assertNotIn("Data Club", [c["name"] for c in m["competitors"]])
        self.assertIn("Data Club", [c["name"] for c in m["institutions"]])


class TestStatisticsHygiene(unittest.TestCase):
    def test_relative_verdict(self):
        hw13 = {"value": 0.198, "n": 65, "n_prompts": 32, "ci95": [0.098, 0.359]}
        self.assertEqual(metrics.add_verdict(dict(hw13), "mention_rate")["verdict"], "wide")
        zero = {"value": 0.0, "n": 13, "n_prompts": 8, "ci95": [0.0, 0.30]}
        self.assertEqual(metrics.add_verdict(dict(zero), "identity_fusion_rate")["verdict"], "wide")
        ok = {"value": 0.30, "n": 200, "n_prompts": 40, "ci95": [0.20, 0.40]}  # +/-0.10 <= 0.15
        self.assertEqual(metrics.add_verdict(dict(ok), "mention_rate")["verdict"], "ok")
        self.assertAlmostEqual(metrics.verdict_threshold(0.02), 0.05)
        self.assertAlmostEqual(metrics.verdict_threshold(0.9), 0.20)  # capped

    def test_paraphrase_clusters_widen(self):
        mi = pipeline(P_HALF, seed=5, reps=3)
        base = compute(mi)["overall"]["mention_rate"]
        for p in mi["prompts"]:
            if p["id"] in ("p02", "p03"):
                p["paraphrase_of"] = "p01"
            if p["id"] in ("p05", "p06"):
                p["paraphrase_of"] = "p04"
        cl = compute(mi)["overall"]["mention_rate"]
        self.assertEqual(cl["value"], base["value"])
        self.assertEqual(cl["n_clusters"], 2)
        self.assertEqual(cl["n_prompts"], 6)
        self.assertIn("кластер", cl["note"])

    def test_wilson_note(self):
        m = compute(pipeline(P_HALF, seed=1, reps=3))
        self.assertIn("нижняя граница", m["overall"]["mention_rate"]["note"])

    def test_n_failed_excluded(self):
        mi = pipeline(P_HALF, seed=1, reps=3)
        self.assertEqual(compute(mi)["n_failed_excluded"], 1)

    def test_power_prompts(self):
        r = stats.power_prompts(0.68, 0.58, icc=0.6, reps=2)
        self.assertEqual(r["answers_per_side"], 580)  # expert: about 580 for the decrease
        self.assertEqual(r["prompts_per_side"], 290)
        self.assertEqual(stats.power_two_proportions(0.68, 0.78, icc=0.6, reps=2), 489)  # the 488 of exp-21 (rounding)
        self.assertEqual(stats.power_prompts(0.2, 0.3, icc=1.0, reps=4)["prompts_per_side"],
                         stats.power_two_proportions(0.2, 0.3))  # icc 1: repeats add nothing
        self.assertIsNone(stats.power_prompts(0.5, 0.5, 0.3, 2))

    def test_reliability_from_parser_accuracy(self):
        pa = {"n": 30, "mention": {"accuracy": 1.0}, "first_place": {"n": 30, "rate": 0.43},
              "position": {"n": 13, "rate": 0.23}, "identity": {"measured": True, "n": 30, "rate": 0.9},
              "parser_versions": ["b2-parser-0.3"], "labels": "saii_30.json"}
        m = compute(pipeline(P_HALF, seed=1, reps=3), parser_accuracy=pa)
        rel = m["reliability"]
        self.assertEqual(rel["flag"], "unreliable")
        self.assertEqual(rel["by_metric"]["first_place_rate"]["flag"], "unreliable")
        self.assertEqual(rel["by_metric"]["mention_rate"]["flag"], "ok")
        self.assertEqual(m["overall"]["first_place_rate"]["reliability"], "unreliable")


class TestFedorAxes(unittest.TestCase):
    def test_branded_types_never_in_headline(self):
        mi = pipeline(P_HALF, seed=1, reps=2)
        base = compute(mi)["overall"]["mention_rate"]
        for p in mi["prompts"]:
            if p["id"] == "p01":
                p["question_type"] = "single_choice"  # branded type, family left non_branded by mistake
        m = compute(mi)
        self.assertFalse([a for a in m["overall"]["mention_rate"]["den_ids"] if "-p01-" in a])
        self.assertLess(m["overall"]["mention_rate"]["n"], base["n"])
        self.assertTrue(m["by_question_type"]["single_choice"]["branded"])
        self.assertFalse(m["by_question_type"]["single_choice"]["in_headline"])
        self.assertTrue(m["by_question_type"]["open_search"]["in_headline"])

    def test_funnel_statuses_and_sets(self):
        mi = pipeline(P_HALF, seed=1, reps=2)
        ans = mi["answers"]
        ans[0]["status"] = "no_ai_block"
        ans[0]["ok"] = False
        ans[1]["status"] = "links_not_extracted"
        stab = dict(ans[2], answer_id=ans[2]["answer_id"] + "-s", set="stability", rep=7)
        ans.append(stab)
        mi["parsed_list"].append(dict(next(p for p in mi["parsed_list"] if p["answer_id"] == ans[2]["answer_id"]),
                                      answer_id=stab["answer_id"]))
        m = compute(mi)
        f = m["funnel"]["overall"]
        self.assertEqual(f["planned"], len(ans))
        self.assertEqual(f["no_ai_block"], 1)
        self.assertEqual(f["collection_error"], 1)  # the old "a-failed" answer without status
        self.assertEqual(f["links_not_extracted"], 1)
        self.assertEqual(f["stability"], 1)
        self.assertIn(ans[1]["answer_id"], m["overall"]["mention_rate"]["den_ids"])
        self.assertNotIn(ans[0]["answer_id"], m["overall"]["mention_rate"]["den_ids"])
        self.assertNotIn(stab["answer_id"], m["overall"]["mention_rate"]["den_ids"])  # shares from base only
        self.assertEqual(m["stability"]["source"], "stability_set")
        self.assertEqual(set(m["funnel"]["by_engine"]), {"claude-cli", "gemini"})

    def test_stability_proxy_without_set(self):
        m = compute(pipeline(P_HALF, seed=1, reps=3))
        self.assertEqual(m["stability"]["source"], "none")
        self.assertEqual(m["stability"]["proxy"], "base_repeats")
        self.assertIsNotNone(m["stability"]["flip_rate"])

    def test_slices_and_leading(self):
        mi = pipeline(P_HALF, seed=1, reps=2)
        for p in mi["prompts"]:
            if p["id"] == "p06":
                p["slice"] = "short_wu"
            if p["id"] == "p01":
                p["leading"] = True
        m = compute(mi)
        self.assertIn("short_wu", m["by_slice"])
        self.assertFalse([a for a in m["overall"]["mention_rate"]["den_ids"] if "-p06-" in a])
        self.assertEqual(m["sensitivity_leading"]["leading_prompt_ids"], ["p01"])

    def test_presets(self):
        f = sampling.fedor_full()
        self.assertEqual((f["calls_base"], f["calls_stability"], f["calls_total"]), (864, 108, 972))
        self.assertEqual(f["prompts_per_type"], {t: 16 for t in metrics.QUESTION_TYPES})
        w = sampling.width_first(None, engines=2, budget_calls=160)
        self.assertEqual(w["preset"], "width_first")
        self.assertLessEqual(w["calls_total"], 160)
        self.assertEqual(w["base_reps"], 2)
        self.assertTrue(w["stability"]["prompts"] >= 1)


class TestGeoHealth(unittest.TestCase):
    def test_not_enough_data_parts_excluded(self):
        m = compute(pipeline(P_HALF, seed=1, reps=3))
        m["comparison"]["win_rate"] = {"value": 1.0, "n": 5, "n_prompts": 1, "ci95": [0.5, 1.0],
                                       "verdict": "not_enough_data"}
        g = score.geohealth(m, {"score": 0.8}, B=200, by_engine=False)
        ex = {p["id"]: p["reason"] for p in g["excluded_parts"]}
        self.assertIn("comparison", ex)
        self.assertIn("not_enough_data", ex["comparison"])
        self.assertIn("диагноз", g["note"])
        part = next(p for p in g["parts"] if p["id"] == "comparison")
        self.assertEqual(part["weight"], 0.0)


@unittest.skipUnless((SAII / "answers").is_dir(), "SAII measurement not on disk")
class TestExpertProbesOnSAII(unittest.TestCase):
    """The expert's probe scripts as regressions (read-only over the stored measurement)."""

    @classmethod
    def setUpClass(cls):
        def load(M):
            P = json.loads((M / "prompts.json").read_text(encoding="utf-8"))["prompts"]
            ans = [json.loads(Path(f).read_text(encoding="utf-8")) for f in sorted(glob.glob(str(M / "answers/*.json")))]
            par = [json.loads(Path(f).read_text(encoding="utf-8")) for f in sorted(glob.glob(str(M / "parsed/*.json")))]
            return P, ans, par
        cls.P, cls.ans, cls.par = load(SAII)
        rows, _ = metrics._rows([a for a in cls.ans if a.get("ok")], cls.par, cls.P)
        # the expert's probes ran on waves 1-2; wave 3's "short_wu" slice is reported apart (by_slice)
        cls.nb = [r for r in rows if r["family"] == "non_branded" and r["slice"] == metrics.MAIN_SLICE]

    def cells(self, eng):
        rs = [r for r in self.nb if eng is None or r["engine"] == eng]
        c, _, _ = metrics._cells(rs, lambda r: bool(r["p"].get("offer_mentioned")))
        return c

    def test_seed_cluster_intervals(self):
        # seed_cluster.py: t interval over seed clusters: claude [2.7; 36.8], gemini [4.5; 34.2], pooled [10.0; 29.1]
        for eng, want in (("claude-cli", (0.027, 0.368)), ("gemini", (0.045, 0.342)), (None, (0.100, 0.291))):
            lo, hi, m = stats.prompt_interval(self.cells(eng), method="t_prompts")
            self.assertEqual(m, "t_prompts")
            self.assertAlmostEqual(lo, want[0], delta=0.0015, msg=eng)
            self.assertAlmostEqual(hi, want[1], delta=0.0015, msg=eng)
        c = self.cells("claude-cli")
        self.assertEqual(len({x["cluster"] for x in c}), 23)

    def test_intent_engine_i4(self):
        # intent_engine.py: i4 gemini - claude -76 pp, interval below 0 -> distinguishable
        m = metrics.compute_metrics([a for a in self.ans if a.get("ok")], self.par, self.P, {}, {}, {},
                                    facts=False, parser_accuracy=False)
        d = {(x["intent_id"], x["metric"]): x for x in m["engine_by_intent"]["differences"]}
        i4 = d[("i4", "mention_rate")]
        self.assertAlmostEqual(i4["diff"], -0.762, delta=0.001)
        self.assertEqual(i4["verdict"], "distinguishable")
        cl = m["engine_by_intent"]["cells"]["claude-cli"]["i4"]["mention_rate"]
        ge = m["engine_by_intent"]["cells"]["gemini"]["i4"]["mention_rate"]
        self.assertEqual((cl["k"], cl["n"], ge["k"], ge["n"]), (12, 17, 0, 15))
        self.assertNotEqual(d[("all", "mention_rate")]["verdict"], "distinguishable")
        self.assertIn("i4", m["engine_by_intent"]["summary"][0])
        self.assertEqual(m["n_failed_excluded"], 7)  # 7 failed answers on disk (pipeline passes only ok ones)

    @unittest.skipUnless((RERUN / "answers").is_dir(), "hold-out re-run not on disk")
    def test_aa_drift(self):
        # aa_drift.py: gemini mean change +0.212, SD 0.429; MDE at 32 prompts: claude 0.151, gemini 0.218
        P2 = json.loads((RERUN / "prompts.json").read_text(encoding="utf-8"))["prompts"]
        ids = {p["id"] for p in P2}
        a2 = [json.loads(Path(f).read_text(encoding="utf-8")) for f in sorted(glob.glob(str(RERUN / "answers/*.json")))]
        p2 = [json.loads(Path(f).read_text(encoding="utf-8")) for f in sorted(glob.glob(str(RERUN / "parsed/*.json")))]
        rows2, _ = metrics._rows([a for a in a2 if a.get("ok")], p2, P2)
        want = {"claude-cli": (-0.111, 0.296, 0.151), "gemini": (0.212, 0.429, 0.218)}
        for eng, (mean, sd, mde32) in want.items():
            ca = [c for c in self.cells(eng) if c["prompt_id"] in ids]
            cb, _, _ = metrics._cells([r for r in rows2 if r["engine"] == eng and r["family"] == "non_branded"],
                                      lambda r: bool(r["p"].get("offer_mentioned")))
            d = stats.paired_drift(ca, cb)
            self.assertAlmostEqual(d["mean_change"], mean, delta=0.001, msg=eng)
            self.assertAlmostEqual(d["sd"], sd, delta=0.001, msg=eng)
            self.assertAlmostEqual(d["mde"][32], mde32, delta=0.002, msg=eng)


if __name__ == "__main__":
    unittest.main()
