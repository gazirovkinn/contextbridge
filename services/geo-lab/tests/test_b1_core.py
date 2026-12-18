"""B1: schemas, store, budget. No model calls (GEOLAB_NO_LIVE=1)."""
import json
import os
import shutil
import tempfile
import threading
import unittest
from pathlib import Path

os.environ["GEOLAB_NO_LIVE"] = "1"

from geolab import budget, schemas  # noqa: E402
from geolab.store import Store, normalise_domain, slugify  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
STUB = ROOT.parent / "integration" / "stub_geo_report.json"
if not STUB.exists():  # public repo: the contract stub ships next to the MCP server (same file)
    STUB = ROOT / "mcp" / "stub_geo_report.json"


class B1Env(unittest.TestCase):
    """Temp data root and temp runs.jsonl for every test; restores the environment afterwards."""

    def setUp(self):
        self._tmp = tempfile.mkdtemp(prefix="geolab-test-")
        self._saved = {k: os.environ.get(k) for k in ("GEOLAB_DATA", "GEOLAB_RUNS", "GEOLAB_CALL_CAP",
                                                       "GEOLAB_NO_LIVE", "GEOLAB_BUILDER", "GEOLAB_ALLOW_LIVE")}
        os.environ["GEOLAB_DATA"] = os.path.join(self._tmp, "data")
        os.environ["GEOLAB_RUNS"] = os.path.join(self._tmp, "runs.jsonl")
        os.environ["GEOLAB_NO_LIVE"] = "1"
        os.environ.pop("GEOLAB_CALL_CAP", None)
        os.environ.pop("GEOLAB_ALLOW_LIVE", None)
        self.store = Store()

    def tearDown(self):
        for k, v in self._saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        os.environ["GEOLAB_NO_LIVE"] = "1"
        shutil.rmtree(self._tmp, ignore_errors=True)


class TestSchemas(unittest.TestCase):
    def test_stub_report_and_recs_follow_contract(self):
        stub = json.loads(STUB.read_text(encoding="utf-8"))
        self.assertEqual(schemas.validate("contract_report", stub["report"]), [])
        for r in stub["recommendations"]:
            self.assertEqual(schemas.validate("contract_recommendation", r), [])

    def test_missing_and_bad_types_reported(self):
        stub = json.loads(STUB.read_text(encoding="utf-8"))["report"]
        bad = dict(stub)
        del bad["caveats"]
        bad["sample"] = {"intents": "3", "prompts": 1, "runs": 2}
        probs = schemas.validate("contract_report", bad)
        self.assertTrue(any("caveats: missing" in p for p in probs))
        self.assertTrue(any("sample.intents" in p for p in probs))

    def test_enum_and_ci_shape(self):
        rec = {"id": "r", "action": "a", "why": "w", "evidence": [], "effort": "huge",
               "expected_effect": "", "remeasure_after_days": 14}
        self.assertTrue(any("effort" in p for p in schemas.validate("contract_recommendation", rec)))
        stub = json.loads(STUB.read_text(encoding="utf-8"))["report"]
        stub["scores"]["ci95"]["mention_rate"] = [0.1]
        self.assertTrue(schemas.validate("contract_report", stub))

    def test_null_scores_allowed(self):
        stub = json.loads(STUB.read_text(encoding="utf-8"))["report"]
        for k in ("mention_rate", "top3_rate", "avg_position", "share_of_voice", "sentiment"):
            stub["scores"][k] = None
        stub["scores"]["ci95"] = {"mention_rate": None, "top3_rate": None}
        self.assertEqual(schemas.validate("contract_report", stub), [])

    def test_answer_and_plan(self):
        ans = {"answer_id": "a-mock-p01-r1", "measurement_id": "m", "engine": "mock", "model": None,
               "prompt_id": "p01", "rep": 1, "ts": "x", "seconds": 0.1, "ok": True, "error": None,
               "prompt_text": "q", "raw_text": "a", "citations": [], "usage": {}, "engine_meta": {}}
        self.assertEqual(schemas.validate("answer", ans), [])
        ans["rep"] = True
        self.assertTrue(schemas.validate("answer", ans))
        with self.assertRaises(KeyError):
            schemas.validate("nope", {})


class TestStore(B1Env):
    def test_measurement_ids_and_files(self):
        mid = self.store.new_measurement("hivedesk.example")
        self.assertRegex(mid, r"^m-hivedesk-example-\d{8}-\d{6}$")
        self.store.write_json(mid, "offer", {"url": "https://www.hivedesk.example/", "domain": "hivedesk.example"})
        self.assertEqual(self.store.read_json(mid, "offer")["domain"], "hivedesk.example")
        self.assertIsNone(self.store.read_json(mid, "missing"))
        self.assertEqual(self.store.read_json(mid, "missing", default=[]), [])
        a = {"answer_id": "a-mock-p01-r1", "ok": True, "raw_text": "x"}
        self.store.save_answer(mid, a)
        self.store.save_parsed(mid, {"answer_id": "a-mock-p01-r1", "brands": []})
        self.assertEqual([x["answer_id"] for x in self.store.iter_answers(mid)], ["a-mock-p01-r1"])
        self.assertEqual(len(list(self.store.iter_parsed(mid))), 1)
        self.assertTrue(self.store.has_answer(mid, "a-mock-p01-r1"))
        self.assertIn(mid, self.store.list_measurements())

    def test_unique_ids_same_second(self):
        a = self.store.new_measurement("x")
        b = self.store.new_measurement("x")
        self.assertNotEqual(a, b)

    def test_latest_for_domain(self):
        m1 = self.store.new_measurement("saii")
        self.store.write_json(m1, "offer", {"url": "https://saii.at/", "domain": "saii.at"})
        m2 = self.store.new_measurement("saii")
        self.store.write_json(m2, "offer", {"url": "https://www.saii.at/events"})
        self.assertEqual(self.store.latest_for_domain("https://www.SAII.at/x"), m2)
        self.assertIsNone(self.store.latest_for_domain("other.org"))
        self.assertIsNone(self.store.latest_for_domain("saii.at", require="report.json"))
        self.store.write_json(m1, "report", {"x": 1})
        self.assertEqual(self.store.latest_for_domain("saii.at", require="report.json"), m1)

    def test_unsafe_ids_rejected(self):
        with self.assertRaises(ValueError):
            self.store.mdir("../etc")
        with self.assertRaises(ValueError):
            self.store.save_answer("m-x", {"answer_id": "../../x"})

    def test_jobs(self):
        self.store.save_job({"job_id": "job-1", "status": "queued", "progress": 0.0, "stage": "q"})
        self.assertEqual(self.store.read_job("job-1")["status"], "queued")
        self.assertIsNone(self.store.read_job("job-2"))

    def test_helpers(self):
        self.assertEqual(normalise_domain("https://www.Example.org/a?b"), "example.org")
        self.assertEqual(normalise_domain("saii.at"), "saii.at")
        self.assertEqual(slugify("Hive Desk Wien!"), "hive-desk-wien")


class TestBudget(B1Env):
    def test_log_and_count(self):
        os.environ["GEOLAB_BUILDER"] = "B1-test"
        self.assertEqual(budget.calls_used(), 0)
        rec = budget.log_run("claude-cli", "sonnet", "engine", True, 1.23456, measurement_id="m-1",
                             input_tokens=10, output_tokens=5, cost_usd=0.01)
        self.assertEqual(budget.calls_used(), 1)
        line = json.loads(Path(os.environ["GEOLAB_RUNS"]).read_text().splitlines()[0])
        for k in ("ts", "engine", "model", "purpose", "ok", "seconds", "builder", "measurement_id",
                  "input_tokens", "output_tokens", "cost_usd"):
            self.assertIn(k, line)
        self.assertEqual(line["builder"], "B1-test")
        self.assertEqual(rec["seconds"], 1.235)
        self.assertEqual(budget.summarise("m-1")["calls"], 1)

    def test_default_builder_unknown_and_failed_calls_count(self):
        os.environ.pop("GEOLAB_BUILDER", None)
        budget.log_run("gemini", None, "engine", False, 0.5, error="timeout")
        self.assertEqual(budget.read_runs()[0]["builder"], "unknown")
        self.assertEqual(budget.calls_used(), 1)

    def test_cap(self):
        os.environ["GEOLAB_CALL_CAP"] = "2"
        budget.check()
        budget.log_run("x", None, "t", True, 0)
        budget.log_run("x", None, "t", True, 0)
        with self.assertRaises(budget.BudgetExceeded):
            budget.check()
        os.environ["GEOLAB_CALL_CAP"] = "3"
        budget.check(1)
        with self.assertRaises(budget.BudgetExceeded):
            budget.check(2)

    def test_default_cap_480(self):
        self.assertEqual(budget.cap(), 480)

    def test_refuses_secret_keys(self):
        with self.assertRaises(ValueError):
            budget.log_run("x", None, "t", True, 0, api_key="nope")

    def test_parallel_appends(self):
        ts = [threading.Thread(target=budget.log_run, args=("x", None, "t", True, 0)) for _ in range(20)]
        [t.start() for t in ts]
        [t.join() for t in ts]
        self.assertEqual(budget.calls_used(), 20)
        for line in Path(os.environ["GEOLAB_RUNS"]).read_text().splitlines():
            json.loads(line)


if __name__ == "__main__":
    unittest.main()
