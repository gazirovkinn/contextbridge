"""B1 round 2: drafts, comparison retargeting from pilot data, experiments in the report, Russian caveats and
sample statement, competitor types, demo without model calls, helper-call limiter, engine stop after failures.
No model calls (GEOLAB_NO_LIVE=1, mock engine, fake helper backend)."""
import contextlib
import importlib.util
import io
import json
import os
import unittest
from pathlib import Path

os.environ["GEOLAB_NO_LIVE"] = "1"

from geolab import budget, llm, pipeline, schemas  # noqa: E402
from geolab.cli import main as cli_main  # noqa: E402
from geolab.engines import get_engine  # noqa: E402
from geolab.engines.base import Engine, make_result  # noqa: E402
from geolab.report import ISOLATION_CAVEATS, TYPE_UNKNOWN, build_report  # noqa: E402
from geolab.runner import run_measurement  # noqa: E402
from tests.test_b1_core import B1Env  # noqa: E402
from tests.test_b1_llm_runner import make_plan, round_robin_allocator, simple_outcome  # noqa: E402
from tests.test_b1_report_mcp import seed_measurement  # noqa: E402

NEEDED = ["sampling", "parser", "entities", "metrics", "judge", "gaps", "recommend", "evidence", "experiments", "prompts"]
MISSING = [m for m in NEEDED if importlib.util.find_spec(f"geolab.{m}") is None]


def fake_helper(purpose, prompt, schema_hint="", **kw):
    """Stands in for llm.call_json: writes a runs.jsonl line like a real call would, returns invalid JSON shape."""
    budget.log_run("llm", "fake", purpose, True, 0.0, **dict(llm._log_extra))
    return {"unexpected": True}


def write_draft(root: Path, comparison_competitor="Ringhotel Lobby Day Pass", ready=True) -> Path:
    offer, jobs, prompts, _ = pipeline.mock_offer_and_prompts()
    for p in prompts["prompts"]:
        if p["family"] == "comparison":
            p["text"] = p["text"].replace("Loftwerk Coworking", comparison_competitor)
            p["competitor"] = comparison_competitor
    d = root / "draft"
    (d / "pages").mkdir(parents=True)
    (d / "pages" / "0.txt").write_text("Hive Desk Wien page text", encoding="utf-8")
    for name, obj in (("offer", offer), ("jobs", jobs), ("prompts", prompts),
                      ("readiness", {"url": offer["url"], "score": 0.5, "checks": []})):
        (d / f"{name}.json").write_text(json.dumps(obj), encoding="utf-8")
    if ready:
        (d / "READY").write_text("")
    return d


@unittest.skipIf(MISSING, "B2/B3 modules missing: " + ", ".join(MISSING))
class TestDraftAudit(B1Env):
    def run_draft_audit(self, draft, **kw):
        calls = {}
        import geolab.gaps as gaps_mod
        import geolab.recommend as rec_mod
        orig_g, orig_r = gaps_mod.find_gaps, rec_mod.recommend

        def spy_gaps(*a, **k):
            calls["gaps"] = k
            return orig_g(*a, **k)

        def spy_rec(*a, **k):
            calls["recommend"] = k
            return orig_r(*a, **k)
        gaps_mod.find_gaps, rec_mod.recommend = spy_gaps, spy_rec
        try:
            mid = pipeline.audit(None, ["mock"], 60, store=self.store, from_draft=draft, fetch=False,
                                 llm=llm.Limited(4, fn=fake_helper), **kw)
        finally:
            gaps_mod.find_gaps, rec_mod.recommend = orig_g, orig_r
        return mid, calls

    def test_from_draft_requires_ready(self):
        d = write_draft(Path(self._tmp), ready=False)
        with self.assertRaises(pipeline.DraftNotReady):
            pipeline.audit(None, ["mock"], 20, store=self.store, from_draft=d)
        self.assertEqual(self.store.list_measurements(), [])
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(cli_main(["audit", "--from-draft", str(d), "--engines", "mock"]), 5)

    def test_from_draft_end_to_end(self):
        d = write_draft(Path(self._tmp))
        mid, calls = self.run_draft_audit(d)
        # draft files reused, not regenerated
        self.assertEqual(self.store.read_json(mid, "offer")["name"], "Hive Desk Wien")
        self.assertEqual(self.store.read_json(mid, "readiness")["score"], 0.5)
        self.assertTrue((self.store.mdir(mid) / "pages" / "0.txt").exists())
        # B3 keyword arguments
        self.assertIn("i1", [i["id"] for i in calls["gaps"]["jobs"]["intents"]])
        self.assertTrue(calls["gaps"]["prompts"])
        self.assertEqual(calls["recommend"]["offer"]["name"], "Hive Desk Wien")
        # comparison retargeted to the most mentioned direct competitor of the pilot
        plan = self.store.read_json(mid, "plan")
        rt = plan["retarget"]
        self.assertTrue(rt["applied"])
        self.assertNotEqual(rt["to"], "Ringhotel Lobby Day Pass")
        self.assertGreater(rt["answers_mentioning"], 0)
        self.assertEqual(rt["pilot_answers"], 12)
        comp = [p for p in self.store.read_json(mid, "prompts")["prompts"] if p["family"] == "comparison"][0]
        self.assertEqual(comp["competitor_original"], "Ringhotel Lobby Day Pass")
        self.assertIn(rt["to"], comp["text"])
        asked = [a for a in self.store.iter_answers(mid) if a["prompt_id"] == comp["id"]]
        self.assertTrue(asked and all(rt["to"] in a["prompt_text"] for a in asked))
        # experiments in registry and in the report
        rep = self.store.read_json(mid, "report")
        exps = rep["full"]["experiments"]
        self.assertGreaterEqual(len(exps), 5)
        for e in exps:
            self.assertEqual(e["status"], "planned")
            self.assertEqual(e["baseline_measurement_id"], mid)
            self.assertIn("mde", e)
            self.assertIn("control", e)
        reg = json.loads((Path(os.environ["GEOLAB_DATA"]) / "experiments" / "registry.json").read_text())
        self.assertGreaterEqual(len([e for e in reg["experiments"] if e["baseline_measurement_id"] == mid]), 5)
        # helper cap respected, helper lines tagged with the measurement
        helper_lines = [r for r in budget.read_runs() if r["engine"] == "llm"]
        self.assertLessEqual(len(helper_lines), 4)
        self.assertTrue(all(r.get("measurement_id") == mid for r in helper_lines))
        self.assertEqual(schemas.validate("report", rep), [])
        self.assertTrue(rep["full"]["sample_statement"])

    def test_experiments_not_duplicated_on_reanalyse(self):
        d = write_draft(Path(self._tmp))
        mid, _ = self.run_draft_audit(d)
        n1 = len(self.store.read_json(mid, "experiments"))
        pipeline.analyse(mid, store=self.store, fetch=False, write_html=False)
        reg = json.loads((Path(os.environ["GEOLAB_DATA"]) / "experiments" / "registry.json").read_text())
        self.assertEqual(len([e for e in reg["experiments"] if e["baseline_measurement_id"] == mid]), n1)


class TestReportRound2(B1Env):
    def test_isolation_caveats_and_sample_statement(self):
        mid, _, _ = seed_measurement(self.store, domain="saii.at", engine="claude-cli")
        plan = self.store.read_json(mid, "plan")
        plan["engines"] = ["claude-cli", "gemini"]
        self.store.write_json(mid, "plan", plan)
        rep = build_report(self.store, mid)
        self.assertIn(ISOLATION_CAVEATS["claude-cli"], rep["caveats"])
        self.assertIn(ISOLATION_CAVEATS["gemini"], rep["caveats"])
        st = rep["full"]["sample_statement"]
        self.assertTrue(st[0].startswith("Что поддерживает выборка"))
        self.assertTrue(any("Не поддерживает" in x for x in st))
        self.assertTrue(all(x in rep["caveats"] for x in st))
        self.assertTrue(any("±" in x for x in st))

    def test_competitor_type_only_when_model_typed(self):
        mid, _, _ = seed_measurement(self.store)
        self.store.write_json(mid, "entities", {"built_by": "llm", "entities": [
            {"id": "e1", "name": "Loftwerk Coworking", "type": "direct", "type_source": "llm"},
            {"id": "e5", "name": "Café Mélange am Ring", "type": "direct", "type_source": "rules"}]})
        rep = build_report(self.store, mid)
        types = {c["name"]: c["type"] for c in rep["competitors"]}
        self.assertEqual(types["Loftwerk Coworking"], "direct")
        self.assertEqual(types["Café Mélange am Ring"], TYPE_UNKNOWN)

    def test_demo_uses_saved_saii_without_reanalysis(self):
        mid, _, _ = seed_measurement(self.store, domain="saii.at", engine="claude-cli")
        before = sorted(p.name for p in (self.store.mdir(mid) / "parsed").glob("*.json"))
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(cli_main(["demo"]), 0)
        text = out.getvalue()
        self.assertIn(mid, text)
        self.assertIn("report.html", text)
        # D4a round 4: demo prints report.render_headline_text (D4b) when present, else the old lines
        self.assertTrue("в 2 из 6 ответов" in text or "95% по промптам [10.0%; 90.0%]" in text, text)
        self.assertNotIn("GeoHealth", text)
        self.assertEqual(sorted(p.name for p in (self.store.mdir(mid) / "parsed").glob("*.json")), before)
        self.assertEqual(budget.calls_used(), 0)


class TestHelperLimiter(B1Env):
    def test_limit_counts_own_lines_only(self):
        lim = llm.Limited(2, fn=fake_helper)
        budget.log_run("claude-cli", "x", "engine", True, 0)  # someone else's line
        lim("a", "p")
        lim("b", "p")
        with self.assertRaises(llm.HelperBudgetExceeded):
            lim("c", "p")
        self.assertEqual(lim.used(), 2)
        self.assertEqual(lim.refused, 1)
        self.assertEqual(budget.calls_used(), 3)

    def test_log_context(self):
        llm.set_log_context(measurement_id="m-x")
        try:
            fake_helper("t", "p")
        finally:
            llm.set_log_context()
        self.assertEqual(budget.read_runs()[-1]["measurement_id"], "m-x")
        self.assertEqual(llm._log_extra, {})


class TestEngineStop(B1Env):
    def test_engine_stopped_after_six_failures_other_engine_finishes(self):
        class Broken(Engine):
            name, model = "broken", None

            def ask(self, prompt_text, **ctx):
                return make_result(self.name, None, prompt_text, "", ok=False, error="quota")
        from geolab.engines.mock import MockWorld
        w = MockWorld.load()
        prompts = [{k: p[k] for k in ("id", "intent_id", "family", "language", "text")} for p in w.prompts]
        mid = self.store.new_measurement("x")
        plan = make_plan(prompts, ["mock", "broken"], max_reps=3)
        broken = Broken()
        plan = run_measurement(self.store, mid, prompts, plan, w.offer,
                               engines={"mock": get_engine("mock"), "broken": broken},
                               allocator=round_robin_allocator, outcome_fn=simple_outcome, log=lambda m: None)
        self.assertIn("broken", plan["engines_stopped"])
        self.assertGreaterEqual(plan["failures"]["broken"], 7)
        self.assertLessEqual(plan["failures"]["broken"], 9)  # at most 3 calls were already in flight
        ok = [a for a in self.store.iter_answers(mid) if a["ok"]]
        self.assertTrue(all(a["engine"] == "mock" for a in ok))
        nb = sum(p["family"] == "non_branded" for p in prompts)
        self.assertEqual(len(ok), nb * 3 + (len(prompts) - nb) * 2)


if __name__ == "__main__":
    unittest.main()
