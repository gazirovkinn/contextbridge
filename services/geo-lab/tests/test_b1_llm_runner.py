"""B1: llm helper (JSON extraction, retry, gating) and runner (pilot, adaptive, resume, budget, failures).
No model calls: llm uses an injected backend, runner uses the mock engine and an injected allocator/outcome_fn."""
import os
import threading
import time
import unittest

os.environ["GEOLAB_NO_LIVE"] = "1"

from geolab import budget, llm  # noqa: E402
from geolab.engines import get_engine  # noqa: E402
from geolab.engines.base import Engine, LiveDisabled, make_result  # noqa: E402
from geolab.engines.mock import MockWorld  # noqa: E402
from geolab.runner import answer_id, run_measurement  # noqa: E402
from tests.test_b1_core import B1Env  # noqa: E402


class TestExtractJson(unittest.TestCase):
    def test_variants(self):
        self.assertEqual(llm.extract_json('{"a": 1}'), {"a": 1})
        self.assertEqual(llm.extract_json('Sure!\n```json\n{"a": [1, 2]}\n```\nDone.'), {"a": [1, 2]})
        self.assertEqual(llm.extract_json('Here: [{"x": "}"}] trailing'), [{"x": "}"}])
        self.assertEqual(llm.extract_json('{"a": [1, 2,],}'), {"a": [1, 2]})
        self.assertEqual(llm.extract_json('text {"outer": {"inner": "a \\" b"}} more {"x":1}'),
                         {"outer": {"inner": 'a " b'}})
        with self.assertRaises(ValueError):
            llm.extract_json("no json here")


class TestLlmCalls(B1Env):
    def tearDown(self):
        llm.set_backend(None)
        super().tearDown()

    def test_no_live_raises(self):
        llm.set_backend(None)
        with self.assertRaises(LiveDisabled):
            llm.call_json("t", "x")
        with self.assertRaises(LiveDisabled):
            llm.call_text("t", "x")
        self.assertEqual(budget.calls_used(), 0)

    def test_call_json_retries_once(self):
        calls = []

        def backend(prompt, purpose, model, web):
            calls.append(prompt)
            return "oops, not json" if len(calls) == 1 else '{"ok": true}'
        llm.set_backend(backend)
        self.assertEqual(llm.call_json("t", "give json", schema_hint='{"ok": bool}'), {"ok": True})
        self.assertEqual(len(calls), 2)
        self.assertIn("Return ONLY valid JSON", calls[0])
        self.assertIn('{"ok": bool}', calls[0])

    def test_call_json_gives_up_after_one_retry(self):
        calls = []
        llm.set_backend(lambda p, pu, m, w: calls.append(1) or "never json")
        with self.assertRaises(llm.LLMError):
            llm.call_json("t", "x")
        self.assertEqual(len(calls), 2)

    def test_call_text_model_and_web(self):
        seen = {}

        def backend(prompt, purpose, model, web):
            seen.update(model=model, web=web, purpose=purpose)
            return "hello"
        llm.set_backend(backend)
        self.assertEqual(llm.call_text("judge", "x"), "hello")
        self.assertEqual(seen, {"model": "sonnet", "web": False, "purpose": "judge"})


# ------------------------------------------------------------------------------ runner

def simple_outcome(raw_text, offer):
    t = raw_text.lower()
    return any(n.lower() in t for n in [offer["name"]] + offer.get("aliases", []))


def make_plan(prompts, engines, budget_calls=200, pilot=2, max_reps=4):
    cells = [{"prompt_id": p["id"], "engine": e, "reps_done": 0, "family": p["family"],
              "adaptive": p["family"] == "non_branded"} for p in prompts for e in engines]
    return {"engines": list(engines), "budget_calls": budget_calls, "pilot_reps": pilot, "max_reps": max_reps,
            "target_halfwidth": 0.1, "cells": cells, "calls_made": 0, "stop_reason": None, "history": []}


def round_robin_allocator(plan, outcomes):
    """Adds one rep to every adaptive cell below max_reps; stops when none is left."""
    batch = [(c["prompt_id"], c["engine"]) for c in plan["cells"]
             if c.get("adaptive") and len(outcomes.get((c["prompt_id"], c["engine"]), [])) < plan["max_reps"]]
    if not batch:
        plan["stop_reason"] = "max_reps"
    return batch


class CountingEngine(Engine):
    def __init__(self, inner, fail_every=0, sleep=0.0):
        self.inner, self.name, self.model = inner, inner.name, inner.model
        self.calls, self.fail_every, self.sleep = [], fail_every, sleep
        self.active, self.max_active = 0, 0
        self._lock = threading.Lock()

    def ask(self, prompt_text, **ctx):
        with self._lock:
            self.calls.append((ctx.get("prompt_id"), ctx.get("rep")))
            self.active += 1
            self.max_active = max(self.max_active, self.active)
            n = len(self.calls)
        try:
            if self.sleep:
                time.sleep(self.sleep)
            if self.fail_every and n % self.fail_every == 0:
                return make_result(self.name, self.model, prompt_text, "", ok=False, error="simulated failure")
            return self.inner.ask(prompt_text, **ctx)
        finally:
            with self._lock:
                self.active -= 1


class TestRunner(B1Env):
    def setUp(self):
        super().setUp()
        self.world = MockWorld.load()
        self.offer = self.world.offer
        self.prompts = [{k: p[k] for k in ("id", "intent_id", "family", "language", "text")} for p in self.world.prompts]
        self.mid = self.store.new_measurement("hivedesk")

    def test_pilot_then_adaptive_then_resume(self):
        eng = CountingEngine(get_engine("mock", seed=5))
        plan = make_plan(self.prompts, ["mock"], max_reps=4)
        plan = run_measurement(self.store, self.mid, {"prompts": self.prompts}, plan, self.offer,
                               engines={"mock": eng}, allocator=round_robin_allocator, outcome_fn=simple_outcome,
                               log=lambda m: None)
        n_nb = sum(p["family"] == "non_branded" for p in self.prompts)
        n_other = len(self.prompts) - n_nb
        self.assertEqual(len(eng.calls), n_nb * 4 + n_other * 2)
        self.assertEqual(plan["stop_reason"], "max_reps")
        answers = list(self.store.iter_answers(self.mid))
        self.assertEqual(len(answers), len(eng.calls))
        a = self.store.read_answer(self.mid, answer_id("mock", "p01", 3))
        self.assertEqual(a["measurement_id"], self.mid)
        self.assertEqual(a["family"], "non_branded")
        self.assertEqual({c["reps_done"] for c in plan["cells"] if c["adaptive"]}, {4})
        self.assertEqual(self.store.read_json(self.mid, "plan")["calls_made"], len(answers))
        self.assertEqual(plan["history"][0]["phase"], "pilot")
        # resume: nothing re-asked
        eng2 = CountingEngine(get_engine("mock", seed=5))
        plan2 = make_plan(self.prompts, ["mock"], max_reps=4)
        run_measurement(self.store, self.mid, self.prompts, plan2, self.offer, engines={"mock": eng2},
                        allocator=round_robin_allocator, outcome_fn=simple_outcome, log=lambda m: None)
        self.assertEqual(eng2.calls, [])

    def test_allocator_receives_outcomes(self):
        seen = []

        def alloc(plan, outcomes):
            seen.append(dict(outcomes))
            plan["stop_reason"] = "target_reached"
            return []
        plan = make_plan(self.prompts[:2], ["mock"])
        plan = run_measurement(self.store, self.mid, self.prompts[:2], plan, self.offer, engines=["mock"],
                               allocator=alloc, outcome_fn=simple_outcome, log=lambda m: None)
        self.assertEqual(plan["stop_reason"], "target_reached")
        self.assertEqual(set(seen[0]), {("p01", "mock"), ("p02", "mock")})
        self.assertTrue(all(len(v) == 2 and set(v) <= {0, 1} for v in seen[0].values()))
        # outcome matches the mock's ground truth
        for a in self.store.iter_answers(self.mid):
            truth = "offer" in a["engine_meta"]["true_mentions"]
            rep_index = a["rep"] - 1
            self.assertEqual(seen[0][(a["prompt_id"], "mock")][rep_index], int(truth))

    def test_branded_cells_never_get_adaptive_reps(self):
        def greedy(plan, outcomes):
            if len(plan["history"]) > 3:
                plan["stop_reason"] = "max_reps"
                return []
            return [("p07", "mock"), ("p08", "mock"), ("p01", "mock")]
        plan = make_plan(self.prompts, ["mock"])
        run_measurement(self.store, self.mid, self.prompts, plan, self.offer, engines=["mock"],
                        allocator=greedy, outcome_fn=simple_outcome, log=lambda m: None)
        reps = {}
        for a in self.store.iter_answers(self.mid):
            reps[a["prompt_id"]] = reps.get(a["prompt_id"], 0) + 1
        self.assertEqual(reps["p07"], 2)
        self.assertEqual(reps["p08"], 2)
        self.assertGreater(reps["p01"], 2)

    def test_plan_budget_stops(self):
        eng = CountingEngine(get_engine("mock"))
        plan = make_plan(self.prompts, ["mock"], budget_calls=10)
        plan = run_measurement(self.store, self.mid, self.prompts, plan, self.offer, engines={"mock": eng},
                               allocator=round_robin_allocator, outcome_fn=simple_outcome, log=lambda m: None)
        self.assertEqual(len(eng.calls), 10)
        self.assertEqual(plan["stop_reason"], "budget")

    def test_call_cap_stops(self):
        class CapEngine(Engine):
            name, model = "capped", "x"

            def ask(self, prompt_text, **ctx):
                budget.check(1)
                budget.log_run(self.name, self.model, "engine", True, 0.0)
                return make_result(self.name, self.model, prompt_text, "Hive Desk Wien is good")
        os.environ["GEOLAB_CALL_CAP"] = "3"
        plan = make_plan(self.prompts[:4], ["capped"])
        plan = run_measurement(self.store, self.mid, self.prompts[:4], plan, self.offer,
                               engines={"capped": CapEngine()}, allocator=round_robin_allocator,
                               outcome_fn=simple_outcome, log=lambda m: None)
        self.assertEqual(plan["stop_reason"], "budget")
        self.assertEqual(budget.calls_used(), 3)
        self.assertEqual(len([a for a in self.store.iter_answers(self.mid)]), 3)

    def test_failures_retried_same_id_then_dropped(self):
        eng = CountingEngine(get_engine("mock"), fail_every=3)
        plan = make_plan(self.prompts[:3], ["mock"], max_reps=3)
        plan = run_measurement(self.store, self.mid, self.prompts[:3], plan, self.offer, engines={"mock": eng},
                               allocator=round_robin_allocator, outcome_fn=simple_outcome, log=lambda m: None)
        ok = [a for a in self.store.iter_answers(self.mid) if a["ok"]]
        bad = [a for a in self.store.iter_answers(self.mid) if not a["ok"]]
        asked = [c for c in eng.calls]
        self.assertGreater(len(asked), len(ok))
        self.assertTrue(any(asked.count(c) > 1 for c in asked), "a failed rep is re-asked under the same id")
        self.assertGreaterEqual(len(ok), 7)
        for a in bad:  # a failed file only survives for a cell dropped after two failures in this run
            self.assertNotIn(a["answer_id"], {x["answer_id"] for x in ok})

    def test_always_failing_engine_terminates(self):
        class Dead(Engine):
            name, model = "dead", None

            def ask(self, prompt_text, **ctx):
                raise RuntimeError("down")
        plan = make_plan(self.prompts[:2], ["dead"])
        plan = run_measurement(self.store, self.mid, self.prompts[:2], plan, self.offer, engines={"dead": Dead()},
                               allocator=round_robin_allocator, outcome_fn=simple_outcome, log=lambda m: None)
        self.assertIn(plan["stop_reason"], ("engine_errors", "max_reps", "target_reached"))
        self.assertEqual(list(self.store.iter_answers(self.mid)), [])

    def test_parallelism_at_most_three(self):
        eng = CountingEngine(get_engine("mock"), sleep=0.05)
        plan = make_plan(self.prompts[:6], ["mock"], max_reps=2)
        run_measurement(self.store, self.mid, self.prompts[:6], plan, self.offer, engines={"mock": eng},
                        allocator=round_robin_allocator, outcome_fn=simple_outcome, log=lambda m: None)
        self.assertLessEqual(eng.max_active, 3)
        self.assertGreaterEqual(eng.max_active, 2)

    def test_live_disabled_propagates(self):
        plan = make_plan(self.prompts[:1], ["claude-cli"])
        with self.assertRaises(LiveDisabled):
            run_measurement(self.store, self.mid, self.prompts[:1], plan, self.offer, engines=["claude-cli"],
                            allocator=round_robin_allocator, outcome_fn=simple_outcome, log=lambda m: None)
        self.assertEqual(budget.calls_used(), 0)


if __name__ == "__main__":
    unittest.main()
