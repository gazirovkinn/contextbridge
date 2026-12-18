"""Round 2 (research R4/R3): first-place rate, slice verdicts, engine differences, width-over-depth sizing,
power and difference-in-differences, GeoHealth by engine, look-alike entities, measurement labels."""
import json
import os
import random
import unittest

os.environ.setdefault("GEOLAB_NO_LIVE", "1")

from geolab import entities, metrics, parser, sampling, score, stats  # noqa: E402
from tests.test_b2_metrics_score import ENGINES, JOBS, OFFER, P_HALF, fake_llm, pipeline  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
SLICES = ("overall", "by_engine", "by_intent", "by_language")


def compute(mi):
    return metrics.compute_metrics(mi["answers"], mi["parsed_list"], mi["prompts"], mi["jobs"], mi["offer"],
                                   mi["entities"])


class TestHeadlineAndVerdicts(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.mi = pipeline(P_HALF, llm=fake_llm)
        cls.m = compute(cls.mi)

    def _metric_sets(self):
        yield "overall", self.m["overall"]
        for sl in SLICES[1:]:
            for k, ms in self.m[sl].items():
                yield "%s.%s" % (sl, k), ms

    def test_first_place_rate_everywhere(self):
        for where, ms in self._metric_sets():
            with self.subTest(where):
                self.assertIn("first_place_rate", ms)
        pmap = {p["answer_id"]: p for p in self.mi["parsed_list"]}
        fp = self.m["overall"]["first_place_rate"]
        self.assertTrue(all(pmap[i]["offer_position"] == 1 for i in fp["num_ids"]))
        self.assertEqual(fp["n"], self.m["overall"]["mention_rate"]["n"])  # denominator: all answers
        self.assertLessEqual(fp["value"], self.m["overall"]["top3_rate"]["value"])
        self.assertTrue(all("first_place_rate" in c for c in self.m["competitors"]))

    def test_avg_position_is_descriptive(self):
        self.assertIn("не заголовочная", self.m["overall"]["avg_position"]["note"])

    def test_every_slice_metric_has_a_verdict(self):
        allowed = {"ok", "wide", "not_enough_data"}
        for where, ms in self._metric_sets():
            for name, metric in ms.items():
                with self.subTest(where=where, metric=name):
                    self.assertIn(metric["verdict"], allowed)
                    self.assertTrue(metric["verdict_reason"])
        # 3 prompts per intent -> not enough data
        self.assertEqual(self.m["by_intent"]["i1"]["mention_rate"]["verdict"], "not_enough_data")
        self.assertIn("выводов не делать", self.m["by_intent"]["i1"]["mention_rate"]["verdict_reason"])
        self.assertEqual(self.m["verdict_rule"]["min_prompts"], 4)
        self.assertEqual(self.m["verdict_rule"]["max_halfwidth"], 0.20)

    def test_verdict_rule_thresholds(self):
        base = {"value": 0.5, "n": 40, "n_prompts": 8, "ci95": [0.45, 0.55]}
        self.assertEqual(metrics.add_verdict(dict(base))["verdict"], "ok")
        self.assertEqual(metrics.add_verdict(dict(base, ci95=[0.2, 0.8]))["verdict"], "wide")
        self.assertEqual(metrics.add_verdict(dict(base, n_prompts=3))["verdict"], "not_enough_data")
        self.assertEqual(metrics.add_verdict(dict(base, n=7))["verdict"], "not_enough_data")
        self.assertEqual(metrics.add_verdict(dict(base, value=None))["verdict"], "not_enough_data")
        self.assertEqual(metrics.add_verdict(dict(base, value=2.0, ci95=[1.5, 2.6]), "avg_position")["verdict"], "ok")

    def test_headline_block(self):
        h = self.m["headline"]
        self.assertEqual(set(h["by_engine"]), set(ENGINES))
        self.assertEqual(set(h["by_intent"]), {"i1", "i2"})
        for e in ENGINES:
            self.assertEqual(set(h["by_engine"][e]), {"mention_rate", "first_place_rate"})
            self.assertEqual(h["by_engine"][e]["mention_rate"], self.m["by_engine"][e]["mention_rate"])
        json.dumps(self.m)

    def test_main_run_sizing_present(self):
        sz = self.m["main_run_sizing"]
        self.assertIn("recommended", sz)
        self.assertIn(sz["recommended"]["reps"], (2, 3))


class TestEngineDifference(unittest.TestCase):
    def test_signal_noise_underpowered(self):
        mi = pipeline(P_HALF, p_engine={"claude-cli": 0.0, "gemini": 1.0}, reps=3)
        ed = compute(mi)["engine_difference"]
        self.assertEqual(len(ed), 1)
        self.assertEqual((ed[0]["engine_a"], ed[0]["engine_b"]), ("claude-cli", "gemini"))
        self.assertEqual(ed[0]["verdict"], "distinguishable")  # D2 13.12: words instead of signal / noise
        self.assertEqual(ed[0]["verdict_legacy"], "signal")
        self.assertAlmostEqual(ed[0]["diff"], 1.0)
        same = compute(pipeline(P_HALF, p_engine={"claude-cli": 0.5, "gemini": 0.5}, seed=4))["engine_difference"][0]
        self.assertIn(same["verdict"], ("not_distinguishable", "distinguishable"))
        if same["verdict"] == "not_distinguishable":
            self.assertIn("не различимо, наименьшая различимая разница", same["verdict_reason"])
            self.assertNotIn("noise", same["verdict_reason"])
        self.assertTrue(same["ci95"][0] <= same["diff"] <= same["ci95"][1])
        few = compute(pipeline({"p01": .5, "p02": .5, "p03": .5, "p04": .5}, n_prompts=4))["engine_difference"][0]
        self.assertEqual(few["verdict"], "underpowered")


class TestLabels(unittest.TestCase):
    def test_measurement_labels(self):
        mi = pipeline(P_HALF)
        for i, a in enumerate(mi["answers"]):
            a["surface"] = "api" if i % 2 else "cli"
            a["engine_meta"] = {"web_search": True, "locale": "de-AT"}
        lab = compute(mi)["measurement_labels"]
        self.assertEqual(set(lab), {"surface", "web_search", "locale"})
        self.assertEqual(sum(lab["surface"].values()), len(mi["answers"]))
        self.assertEqual(lab["locale"], {"de-AT": len(mi["answers"])})
        self.assertNotIn("measurement_labels", compute(pipeline(P_HALF)))


class TestPowerAndDid(unittest.TestCase):
    def test_power_matches_r4_table4(self):
        for p0, p1, n in [(0.1, 0.2, 197), (0.1, 0.3, 59), (0.3, 0.4, 354), (0.3, 0.45, 160), (0.3, 0.5, 91),
                          (0.5, 0.6, 385)]:
            with self.subTest(p0=p0, p1=p1):
                self.assertEqual(stats.power_two_proportions(p0, p1), n)
        self.assertEqual(stats.power_two_proportions(0.3, 0.4, icc=0.3, reps=2), 460)  # 353.2 * 1.3 = 459.2
        self.assertIsNone(stats.power_two_proportions(0.3, 0.3))

    def test_planned_power(self):
        small = [{"prompt_id": "p%d" % i, "engine": "e", "outcomes": [1, 0]} for i in range(6)]
        r = stats.planned_power(small, 0.10)
        self.assertEqual(r["verdict"], "underpowered")
        self.assertEqual(r["runs_available"], 12)
        self.assertGreater(r["runs_needed_per_side"], 12)
        big = [{"prompt_id": "p%d" % i, "engine": "e", "outcomes": [1, 0] * 5} for i in range(60)]
        self.assertEqual(stats.planned_power(big, 0.30)["verdict"], "powered")

    def _did_inputs(self, treated_to, control_to):
        ids = ["p%02d" % i for i in range(1, 13)]
        base = pipeline({k: 0.2 for k in ids}, seed=1, n_prompts=12, reps=4)
        fol = pipeline({k: (treated_to if i < 6 else control_to) for i, k in enumerate(ids)}, seed=2,
                       n_prompts=12, reps=4)
        return base, fol, ids[:6], ids[6:]

    def test_did_signal(self):
        a, b, tr, co = self._did_inputs(0.95, 0.2)
        r = metrics.compare(a, b, treated_prompt_ids=tr, control_prompt_ids=co)
        self.assertEqual(r["verdict"], "signal")
        self.assertGreater(r["did"]["diff"], 0.5)
        self.assertEqual(r["effect"]["basis"], "did")
        self.assertEqual(r["treated"]["n_prompts"], 6)
        self.assertEqual(r["control_prompts"]["n_prompts"], 6)
        self.assertEqual(r["control_diff"], r["control_prompts"]["diff"])
        for k in ("b", "diff", "ci95", "control"):  # keys B3's experiments.py reads
            self.assertIn(k, r)
        json.dumps(r)

    def test_did_noise_when_controls_move_too(self):
        a, b, tr, co = self._did_inputs(0.95, 0.95)
        r = metrics.compare(a, b, treated_prompt_ids=tr, control_prompt_ids=co)
        self.assertEqual(r["verdict"], "noise")
        self.assertEqual(r["verdict_legacy"], "improved")  # the old rule would have claimed an effect

    def test_did_underpowered_with_few_prompts(self):
        a, b, tr, co = self._did_inputs(0.95, 0.2)
        r = metrics.compare(a, b, treated_prompt_ids=tr[:3], control_prompt_ids=co[:3])
        self.assertEqual(r["verdict"], "underpowered")

    def test_effect_verdict_noise_floor(self):
        v, why = stats.effect_verdict(0.10, [0.05, 0.15], noise_floor=0.12, n_prompts=10)
        self.assertEqual(v, "noise")
        self.assertIn("шум", why)
        self.assertEqual(stats.effect_verdict(0.10, [0.05, 0.15], noise_floor=0.02, n_prompts=10)[0], "signal")
        self.assertEqual(stats.effect_verdict(0.05, [-0.2, 0.3], n_prompts=10, mde_value=0.4)[0], "underpowered")
        self.assertEqual(stats.effect_verdict(0.01, [-0.05, 0.07], n_prompts=10, mde_value=0.06)[0], "noise")


class TestWidthOverDepth(unittest.TestCase):
    def _pilot(self, a, b, P=10, m=3, seed=1):
        rng = random.Random(seed)
        cells = []
        for i in range(P):
            p = rng.betavariate(a, b)
            for e in ("x", "y"):
                cells.append({"prompt_id": "p%d" % i, "engine": e, "outcomes": [1 if rng.random() < p else 0 for _ in range(m)]})
        return cells

    def test_recommends_width(self):
        r = sampling.plan_main_run(self._pilot(0.7, 1.633), ["x", "y"], 300)
        self.assertEqual(r["recommended"]["reps"], 2)
        hw = {o["reps"]: o["expected_halfwidth"] for o in r["options"]}
        self.assertLess(hw[2], hw[10])
        self.assertTrue(all(o["calls"] <= 300 for o in r["options"]))
        self.assertGreater(r["recommended"]["new_prompts"], 0)
        self.assertIn("ширина", r["reason"])
        for k in ("icc", "between_prompt_var", "within_prompt_var", "options", "recommended", "reason"):
            self.assertIn(k, r)

    def test_no_between_variance(self):
        cells = [{"prompt_id": "p%d" % i, "engine": "x", "outcomes": [1, 0, 1, 0]} for i in range(8)]
        r = sampling.plan_main_run(cells, 1, 120)
        self.assertEqual(r["between_prompt_var"], 0.0)
        self.assertEqual(r["recommended"]["reps"], 2)  # ties go to width
        self.assertIn("равноценны", r["reason"])

    def test_tiny_budget(self):
        r = sampling.plan_main_run(self._pilot(1, 1), ["x", "y"], 6)
        self.assertIsNone(r["recommended"])

    def test_rule_text(self):
        plan = sampling.make_plan([{"id": "p01", "family": "non_branded"}], ["x"], 10)
        self.assertIn("never at the value of the estimate", plan["rule"])
        self.assertIn("new paraphrases", plan["rule"])

    def test_max_reps_default_is_3(self):
        import inspect
        self.assertEqual(inspect.signature(sampling.make_plan).parameters["max_reps"].default, 3)
        plan = sampling.make_plan([{"id": "p01", "family": "non_branded"}], ["x"], 100)
        self.assertIn("max_reps=3", plan["rule"])

    def test_stopping_ignores_the_estimate(self):
        # same widths, mirrored outcomes (p and 1-p): the rule must take the same decisions
        prompts = [{"id": "p%02d" % i, "family": "non_branded"} for i in range(1, 7)]
        plan = sampling.make_plan(prompts, ["x"], 60)
        rng = random.Random(3)
        draws = {(p["id"], "x"): [1 if rng.random() < 0.2 else 0 for _ in range(10)] for p in prompts}
        r1 = sampling.run_plan(plan, lambda pid, e, rep: draws[(pid, e)][rep - 1])
        plan2 = sampling.make_plan(prompts, ["x"], 60)
        r2 = sampling.run_plan(plan2, lambda pid, e, rep: 1 - draws[(pid, e)][rep - 1])
        self.assertEqual({k: len(v) for k, v in r1.items()}, {k: len(v) for k, v in r2.items()})

    def test_precision_grid_shows_width(self):
        self.assertIn(8, stats.PRECISION_PROMPTS_GRID)
        self.assertIn(60, stats.PRECISION_PROMPTS_GRID)


class TestGeoHealthByEngine(unittest.TestCase):
    def test_by_engine(self):
        mi = pipeline(P_HALF, llm=fake_llm, p_engine={"claude-cli": 0.1, "gemini": 0.9})
        m = compute(mi)
        g = score.geohealth(m, {"score": 0.6})
        self.assertEqual(set(g["by_engine"]), set(ENGINES))
        self.assertLess(g["by_engine"]["claude-cli"]["score"], g["by_engine"]["gemini"]["score"])
        self.assertNotIn("by_engine", g["by_engine"]["gemini"])
        self.assertIn("разбивк", g["note"])
        self.assertEqual(score.geohealth_by_engine(m, {"score": 0.6}), g["by_engine"])
        self.assertFalse(any(p["metric_ref"].endswith("avg_position") for p in g["parts"]))
        self.assertIsNotNone(m["comparison"]["by_engine"]["gemini"]["value"])
        self.assertIn("gemini", m["accuracy"]["by_engine"])


class TestLookalikes(unittest.TestCase):
    def test_saii_lookalikes(self):
        with open(os.path.join(HERE, "fixtures", "b2", "offers.json"), encoding="utf-8") as fh:
            saii = json.load(fh)["saii"]
        texts = ["1. **SAII** – club\n2. **AI Society Vienna Tech** – big\n3. **SAIC** – small",
                 "1. **SAI Vienna** – meetups\n2. **Data Science Club TU Wien** – data\n3. **SAII** – hackathons"]
        parsed = [parser.parse_answer({"answer_id": "a%d" % i, "raw_text": t}, saii) for i, t in enumerate(texts)]
        E = entities.build_entities(parsed, saii)
        offer = [e for e in E["entities"] if e["type"] == "offer"]
        self.assertEqual(len(offer), 1)
        self.assertEqual(sorted(offer[0]["aliases"])[:2], ["SAII", "saii.at"])
        flagged = {x["name"] for x in E["lookalikes"]}
        self.assertEqual(flagged, {"AI Society Vienna Tech", "SAIC", "SAI Vienna"})
        by = {e["name"]: e for e in E["entities"]}
        self.assertFalse(by["Data Science Club TU Wien"]["lookalike_of_offer"])
        self.assertTrue(by["SAIC"]["lookalike_of_offer"])
        self.assertIn("reason", E["lookalikes"][0])
        self.assertNotEqual(by["SAIC"]["type"], "offer")
        out = entities.apply(parsed, E, saii)
        self.assertEqual([b["is_offer"] for b in out[0]["brands"]], [True, False, False])

    def test_lookalike_reasons(self):
        o = {"name": "Impact Hub Vienna", "aliases": ["Impact Hub"], "domain": "impacthub.net"}
        self.assertIsNotNone(entities.lookalike_reason("Impact Lab", ["impact lab"], o))
        self.assertIsNone(entities.lookalike_reason("The Social Hub Vienna", ["social hub"], o))
        self.assertIsNone(entities.lookalike_reason("Regus", ["regus"], o))


if __name__ == "__main__":
    unittest.main()
