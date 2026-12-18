import os
import random
import unittest

os.environ.setdefault("GEOLAB_NO_LIVE", "1")

from geolab import sampling, stats  # noqa: E402


def mk(pattern):
    """pattern: {(prompt, engine): [0/1,...]} -> cells"""
    return [{"prompt_id": p, "engine": e, "outcomes": o} for (p, e), o in pattern.items()]


class TestBasics(unittest.TestCase):
    def test_wilson_known_values(self):
        lo, hi = stats.wilson(0, 10)
        self.assertAlmostEqual(lo, 0.0, places=6)
        self.assertAlmostEqual(hi, 0.2775, places=3)
        lo, hi = stats.wilson(5, 10)
        self.assertAlmostEqual(lo, 0.2366, places=3)
        self.assertAlmostEqual(hi, 0.7634, places=3)
        self.assertEqual(stats.wilson(0, 0), (0.0, 1.0))

    def test_t975(self):
        self.assertAlmostEqual(stats.t975(5), 2.571)
        self.assertTrue(2.0 < stats.t975(50) < 2.021)
        self.assertTrue(stats.Z975 < stats.t975(1000) < 1.97)
        self.assertEqual(stats.t975(0), float("inf"))

    def test_macro_vs_pooled(self):
        cells = mk({("p1", "e"): [1, 1, 1, 1, 1, 1], ("p2", "e"): [0, 0]})
        self.assertAlmostEqual(stats.cell_rate(cells), 0.5)
        self.assertAlmostEqual(stats.pooled_rate(cells), 0.75)
        self.assertIsNone(stats.cell_rate([]))

    def test_weights(self):
        cells = [{"prompt_id": "p1", "engine": "e", "outcomes": [1], "weight": 3},
                 {"prompt_id": "p2", "engine": "e", "outcomes": [0], "weight": 1}]
        self.assertAlmostEqual(stats.cell_rate(cells), 0.75)


class TestIntervals(unittest.TestCase):
    def setUp(self):
        rng = random.Random(1)
        self.cells = mk({("p%d" % i, e): [1 if rng.random() < (0.2 + 0.07 * i) else 0 for _ in range(3)]
                         for i in range(8) for e in ("a", "b")})

    def test_contains_estimate_and_ordered(self):
        est = stats.cell_rate(self.cells)
        for level in ("run", "prompt"):
            for m in (stats.RUN_METHODS if level == "run" else stats.PROMPT_METHODS):
                with self.subTest(level=level, method=m):
                    lo, hi, used = stats.bootstrap_ci(self.cells, level=level, B=300, seed=0, method=m)
                    self.assertLessEqual(lo, est + 1e-9)
                    self.assertGreaterEqual(hi, est - 1e-9)
                    self.assertTrue(0.0 <= lo <= hi <= 1.0)
                    self.assertTrue(used)

    def test_default_methods_and_prompt_wider_than_run(self):
        lo, hi, m = stats.bootstrap_ci(self.cells, level="prompt")
        rlo, rhi, rm = stats.bootstrap_ci(self.cells, level="run")
        self.assertEqual(m, stats.DEFAULT_METHOD["prompt"])
        self.assertEqual(rm, stats.DEFAULT_METHOD["run"])
        self.assertGreater(hi - lo, rhi - rlo)

    def test_deterministic(self):
        a = stats.bootstrap_ci(self.cells, level="prompt", B=200, seed=7, method="prompt_bootstrap")
        b = stats.bootstrap_ci(self.cells, level="prompt", B=200, seed=7, method="prompt_bootstrap")
        self.assertEqual(a, b)

    def test_all_zero_is_not_a_point(self):
        cells = mk({("p%d" % i, "e"): [0, 0] for i in range(6)})
        lo, hi, m = stats.bootstrap_ci(cells, level="prompt")
        self.assertEqual(lo, 0.0)
        self.assertGreater(hi, 0.05)
        lo, hi, m = stats.bootstrap_ci(cells, level="run")
        self.assertGreater(hi, 0.05)

    def test_design_fallback_wilson_prompts(self):
        cells = mk({("p%d" % i, "e"): [1, 0] for i in range(4)})
        lo, hi, m = stats.prompt_interval(cells, method="prompt_bootstrap")
        self.assertEqual(m, "wilson_prompts")

    def test_single_prompt(self):
        cells = mk({("p1", "a"): [1, 0, 1], ("p1", "b"): [0, 0, 1]})
        lo, hi, m = stats.prompt_interval(cells)
        self.assertTrue(m.endswith("_single_prompt"))

    def test_empty(self):
        self.assertEqual(stats.bootstrap_ci([], level="prompt"), (None, None, "none"))

    def test_unit_interval(self):
        uc = [{"prompt_id": "p%d" % i, "engine": "e", "units": [(float(i % 3 + 1), 1.0), (2.0, 1.0)]} for i in range(6)]
        est, _ = stats.unit_estimate(uc)
        lo, hi, m = stats.unit_interval(uc, "prompt", bounds=(1.0, float("inf")))
        self.assertEqual(m, "t_prompts")
        self.assertTrue(lo <= est <= hi)
        lo, hi, m = stats.unit_interval(uc, "run", B=200)
        self.assertEqual(m, "run_bootstrap")


class TestVarianceAndPrecision(unittest.TestCase):
    def test_components_recover_structure(self):
        rng = random.Random(3)
        cells = []
        for i in range(40):
            p = 0.9 if i % 2 else 0.1
            for e in ("a", "b"):
                cells.append({"prompt_id": "p%d" % i, "engine": e, "outcomes": [1 if rng.random() < p else 0 for _ in range(6)]})
        vc = stats.variance_components(cells)
        self.assertAlmostEqual(vc["between_prompt_var"], 0.16, delta=0.05)
        self.assertAlmostEqual(vc["within_prompt_var"], 0.09, delta=0.03)
        self.assertGreater(vc["icc"], 0.5)
        self.assertEqual(vc["n_cells"], 80)

    def test_halfwidth_shrinks(self):
        vc = {"between_prompt_var": 0.05, "engine_prompt_var": 0.01, "within_prompt_var": 0.15}
        h = [stats.expected_halfwidth(vc, P, 2, 2) for P in (4, 8, 16)]
        self.assertTrue(h[0] > h[1] > h[2])
        r = [stats.expected_halfwidth(vc, 8, r, 2) for r in (1, 3, 6)]
        self.assertTrue(r[0] > r[1] > r[2])
        self.assertLess(stats.expected_halfwidth(vc, 8, 2, 2, level="run"), h[1])
        rows = stats.precision_table(vc, engines=2)
        self.assertEqual(len(rows), 11 * 6)
        self.assertEqual(rows[0]["calls"], 4 * 1 * 2)

    def test_zero_variance_floor(self):
        vc = stats.variance_components(mk({("p%d" % i, "e"): [0, 0] for i in range(6)}))
        self.assertGreater(stats.expected_halfwidth(vc, 6, 2, 1), 0)


class TestExperimentsStats(unittest.TestCase):
    def test_clear_improvement(self):
        a = mk({("p%d" % i, e): [0, 0, 0, 0] for i in range(8) for e in ("x", "y")})
        b = mk({("p%d" % i, e): [1, 1, 1, 0] for i in range(8) for e in ("x", "y")})
        d = stats.diff_ci(a, b)
        self.assertAlmostEqual(d["diff"], 0.75)
        self.assertGreater(d["ci95"][0], 0)
        self.assertEqual(stats.verdict(d["ci95"]), "improved")
        self.assertEqual(d["n_pairs"], 16)

    def test_no_change(self):
        rng = random.Random(5)
        a = mk({("p%d" % i, "x"): [1 if rng.random() < 0.4 else 0 for _ in range(3)] for i in range(8)})
        d = stats.diff_ci(a, a)
        self.assertEqual(d["diff"], 0)
        self.assertEqual(stats.verdict(d["ci95"]), "no detectable change")

    def test_mde(self):
        small = mk({("p%d" % i, "x"): [1, 0] for i in range(6)})
        big = mk({("p%d" % i, "x"): [1, 0] * 3 for i in range(12)})
        self.assertGreater(stats.mde(small), stats.mde(big))
        self.assertLess(stats.mde(big), 0.5)


class TestSampling(unittest.TestCase):
    prompts = ([{"id": "p%02d" % i, "family": "non_branded"} for i in range(1, 7)]
               + [{"id": "c1", "family": "comparison"}, {"id": "b1", "family": "brand_probe"}])

    def test_plan_shape(self):
        plan = sampling.make_plan(self.prompts, ["a", "b"], 80)
        self.assertEqual(len(plan["cells"]), 16)
        self.assertEqual(sum(c["adaptive"] for c in plan["cells"]), 12)
        for k in ("engines", "budget_calls", "pilot_reps", "max_reps", "target_halfwidth", "cells", "calls_made",
                  "stop_reason", "history", "rule"):
            self.assertIn(k, plan)

    def test_pilot_then_stop_on_all_zero(self):
        plan = sampling.make_plan(self.prompts, ["a", "b"], 200)
        outcomes = sampling.run_plan(plan, lambda p, e, r: 0)
        self.assertEqual(plan["stop_reason"], "target_reached")
        self.assertEqual(plan["calls_made"], 32)  # pilot only
        self.assertEqual(plan["history"][0]["phase"], "pilot")
        self.assertTrue(all(len(v) == 2 for v in outcomes.values()))

    def test_adaptive_only_non_branded_and_max_reps(self):
        plan = sampling.make_plan(self.prompts, ["a", "b"], 1000, target_halfwidth=0.0)
        self.assertEqual(plan["max_reps"], 3)  # round 2 default: width over depth
        rng = random.Random(0)
        outcomes = sampling.run_plan(plan, lambda p, e, r: 1 if rng.random() < 0.5 else 0)
        self.assertEqual(plan["stop_reason"], "max_reps")
        for (p, e), o in outcomes.items():
            self.assertEqual(len(o), 3 if p.startswith("p") else 2)

    def test_budget_stop(self):
        plan = sampling.make_plan(self.prompts, ["a", "b"], 40, target_halfwidth=0.0)
        rng = random.Random(0)
        sampling.run_plan(plan, lambda p, e, r: 1 if rng.random() < 0.5 else 0)
        self.assertEqual(plan["stop_reason"], "budget")
        self.assertEqual(plan["calls_made"], 40)

    def test_small_budget_reduces_pilot(self):
        plan = sampling.make_plan(self.prompts, ["a", "b"], 10)
        self.assertEqual(plan["pilot_reps_effective"], 1)
        self.assertEqual(sum(c["skipped"] for c in plan["cells"]), 6)
        self.assertTrue(plan["notes"])

    def test_variable_cells_get_more_reps(self):
        plan = sampling.make_plan(self.prompts[:6], ["a"], 200, target_halfwidth=0.08, max_reps=6)
        rng = random.Random(2)
        ps = {"p01": 0.0, "p02": 0.0, "p03": 0.5, "p04": 0.5, "p05": 1.0, "p06": 1.0}
        out = sampling.run_plan(plan, lambda p, e, r: 1 if rng.random() < ps[p] else 0)
        self.assertGreaterEqual(len(out[("p03", "a")]) + len(out[("p04", "a")]),
                                len(out[("p01", "a")]) + len(out[("p02", "a")]))

    def test_failed_cell_does_not_block(self):
        plan = sampling.make_plan(self.prompts[:6], ["a"], 100, target_halfwidth=0.0, max_reps=6)
        outcomes = {}
        for _ in range(50):
            batch = sampling.next_batch(plan, outcomes)
            if not batch:
                break
            for p, e in batch:
                if p == "p01":
                    continue  # engine keeps failing on this cell
                outcomes.setdefault((p, e), []).append(1)
        self.assertIn(plan["stop_reason"], ("max_reps", "budget"))
        self.assertEqual(len(outcomes[("p02", "a")]), 6)

    def test_string_keys_accepted(self):
        plan = sampling.make_plan(self.prompts[:2], ["a"], 50)
        b = sampling.next_batch(plan, {"p01|a": [1, 0], "p02|a": [0, 0]})
        self.assertEqual(plan["calls_made"], 4)
        self.assertIsInstance(b, list)


if __name__ == "__main__":
    unittest.main()
