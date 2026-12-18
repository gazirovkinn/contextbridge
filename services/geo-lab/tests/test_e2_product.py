"""E2: product path URL -> draft -> two gates -> run -> report on the mock engine with fixture pages; status;
add-engine (count first, --yes to start, only the new engine is asked); first-real-run fixes. No model calls."""
import contextlib
import io
import json
import os
import unittest

os.environ["GEOLAB_NO_LIVE"] = "1"

from geolab import pipeline  # noqa: E402
from geolab.cli import main as cli_main  # noqa: E402
from geolab.engines import gemini_agy  # noqa: E402
from geolab.runner import failure_kind, engine_stopped_text  # noqa: E402
from tests.test_b1_core import B1Env  # noqa: E402

ALT_URLS = "https://loftwerk.example/daypass,https://donaukanal-workspace.example/day"


def cli(*argv):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        rc = cli_main(list(argv))
    return rc, out.getvalue(), err.getvalue()


def next_line(out):
    lines = [l for l in out.splitlines() if l.startswith("дальше: ")]
    return lines[-1] if lines else ""


class TestProductPath(B1Env):
    def new(self):
        rc, out, err = cli("new", "https://hivedesk.example/", "--mock", "--name", "Hive Desk Wien",
                           "--market", "Wien, Coworking", "--urls", ALT_URLS)
        self.assertEqual(rc, 0, err)
        return out

    def test_url_to_report_with_both_gates(self):
        out = self.new()
        self.assertIn("этап 2: альтернатив предложено 2", out)
        self.assertIn("этап 3: вопросов", out)
        self.assertIn("geolab confirm hive-desk-wien", next_line(out))
        d = self.store.root / "drafts" / "hive-desk-wien"
        for f in ("offer.json", "jobs.json", "alternatives.json", "prompts.json", "READY_FOR_CONFIRM"):
            self.assertTrue((d / f).exists(), f)
        offer = json.loads((d / "offer.json").read_text())
        self.assertEqual(offer["market_label"], "Wien, Coworking")
        self.assertTrue(offer.get("page_phrases"))
        alts = json.loads((d / "alternatives.json").read_text())["alternatives"]
        self.assertTrue(all(a["status"] == "proposed" for a in alts))
        types = {p["question_type"] for p in json.loads((d / "prompts.json").read_text())["prompts"]}
        self.assertTrue({"open_search", "ranking", "condition", "purchase"} <= types)
        # a second `new` on the same URL does not overwrite the draft
        rc, _, err = cli("new", "https://hivedesk.example/", "--mock", "--name", "Hive Desk Wien", "--urls", ALT_URLS)
        self.assertEqual(rc, 5)
        # status: gate 1 open
        rc, out, _ = cli("status", "hive-desk-wien")
        self.assertIn("шаг человека 1 (подтверждение): открыт", out)
        self.assertIn("geolab confirm", next_line(out))
        # run refuses without both gates (exit 6), and says which gate is open
        rc, _, err = cli("run", "hive-desk-wien")
        self.assertEqual(rc, 6)
        self.assertTrue(err.strip(), "run refusal prints a reason")
        self.assertFalse(list(self.store.mroot.glob("*")) if self.store.mroot.exists() else [])  # nothing measured
        rc, out, err = cli("confirm", "hive-desk-wien", "--by", "test", "--mode", "auto:test", "--market", "yes",
                           "--offer", "yes", "--phrases", "yes", "--accept", "alt-01", "--reject", "alt-02")
        self.assertEqual(rc, 0, err)
        self.assertIn("geolab plan", next_line(out))
        rc, out, err = cli("plan", "hive-desk-wien", "--engines", "mock", "--budget", "100")
        self.assertEqual(rc, 0, err)
        self.assertIn("geolab approve", next_line(out))
        rc, _, err = cli("run", "hive-desk-wien")
        self.assertEqual(rc, 6)  # plan not approved yet
        rc, out, _ = cli("status", "hive-desk-wien")
        self.assertIn("шаг человека 2 (одобрение плана): открыт", out)
        rc, out, err = cli("approve", "hive-desk-wien", "--by", "test", "--mode", "auto:test")
        self.assertEqual(rc, 0, err)
        self.assertIn("geolab run", next_line(out))
        rc, out, err = cli("run", "hive-desk-wien")
        self.assertEqual(rc, 0, err)
        mid = out.splitlines()[0]
        self.assertIn("not_finished 0", out)
        self.assertIn("geolab report hive-desk-wien", next_line(out))
        rc, out, err = cli("report", "hive-desk-wien")
        self.assertEqual(rc, 0, err)
        self.assertIn(f"замер: {mid}", out)
        self.assertIn("называет «Hive Desk Wien»", out)
        self.assertIn("add-engine", next_line(out))
        self.assertTrue(self.store.path(mid, "facts.json").exists())
        self.assertTrue(self.store.path(mid, "report.json").exists())
        st = pipeline.draft_status("hive-desk-wien", store=self.store)
        self.assertEqual((st["gate1_confirmation"], st["gate2_approval"], st["measurement_id"]), ("closed", "closed", mid))
        self.assertEqual(st["queue"]["not_finished"], 0)
        self.assertTrue(st["report"])
        # P2: the gate labels reach the report (both gates, auto mode named), client text neutral
        rep = json.loads(self.store.path(mid, "report.json").read_text())
        ap = rep["full"]["approval"]
        self.assertEqual(ap["status"], "approved")
        self.assertIn("auto:test", ap["label"])
        self.assertTrue(ap["confirmation"] and ap["confirmation"]["label"])
        gates = ((rep["full"]["metrics"].get("verifiable") or {}).get("gates") or {})
        self.assertTrue(gates.get("sentence"))
        self.assertTrue(any(c.startswith("Заголовочные числа") and "запланированных" in c for c in rep["client_caveats"]))
        self.assertTrue(rep["full"]["headline_base"]["planned_kind"] == "planned")
        self.assertIn("fact_rows", rep["full"])
        # the gate record travels with the measurement
        self.assertTrue(self.store.path(mid, "approvals.json").exists())
        self.assertEqual(json.loads(self.store.path(mid, "gates.json").read_text())["approval"]["mode"], "auto:test")

        # add-engine: count only without --yes, nothing asked
        rc, out, err = cli("add-engine", mid, "--engine", "mock-b")
        self.assertEqual(rc, 0, err)
        self.assertIn("вызовов будет сделано: ", out)
        self.assertIn("ничего не вызвано", out)
        self.assertFalse(any(a.get("engine") == "mock-b" for a in self.store.iter_answers(mid)))
        before = {a["answer_id"]: a.get("ts") for a in self.store.iter_answers(mid)}
        # P2: default --questions headline asks only the non-branded questions; `all` (used here) every question
        self.assertIn("вопросы headline", out)
        rc, out, err = cli("add-engine", mid, "--engine", "mock-b", "--reps", "1", "--questions", "all", "--yes")
        self.assertEqual(rc, 0, err)
        new = [a for a in self.store.iter_answers(mid) if a.get("engine") == "mock-b"]
        q = json.loads(self.store.path(mid, "queue").read_text())
        base_prompts = {i["prompt_id"] for i in q["items"] if i["engine"] == "mock" and i["set"] == "base"}
        self.assertEqual({a["prompt_id"] for a in new}, base_prompts)  # same prompts, one rep each
        self.assertEqual(len(new), len(base_prompts))
        after = {a["answer_id"]: a.get("ts") for a in self.store.iter_answers(mid) if a.get("engine") == "mock"}
        self.assertEqual(after, {k: v for k, v in before.items() if k in after})  # old engine untouched
        plan = self.store.read_json(mid, "plan")
        self.assertIn("mock-b", plan["engines"])
        self.assertEqual(plan["added_engines"][-1]["confirmed_by"], "--yes (operator)")
        # a second call has nothing to do
        rc, out, _ = cli("add-engine", mid, "--engine", "mock-b", "--reps", "1", "--questions", "all")
        self.assertIn("вызовов будет сделано: 0", out)
        rc, out, err = cli("report", mid, "--reuse-model-work")
        self.assertEqual(rc, 0, err)
        self.assertIn("mock-b называет", out)

    def test_report_refuses_unfinished_queue(self):
        self.new()
        cli("confirm", "hive-desk-wien", "--by", "t", "--mode", "auto:test", "--market", "yes", "--offer", "yes",
            "--phrases", "yes", "--accept", "alt-01,alt-02")
        cli("plan", "hive-desk-wien", "--engines", "mock", "--budget", "100")
        cli("approve", "hive-desk-wien", "--by", "t", "--mode", "auto:test")
        cli("run", "hive-desk-wien")
        mid = pipeline.resolve_measurement("hive-desk-wien", self.store)
        q = json.loads(self.store.path(mid, "queue").read_text())
        q["counts"]["not_finished"] = 3
        self.store.write_json(mid, "queue", q)
        rc, out, err = cli("report", "hive-desk-wien")
        self.assertEqual(rc, 6)
        self.assertIn("geolab run hive-desk-wien", next_line(out))


class TestFirstRealRunFixes(unittest.TestCase):
    def test_agy_permission_denied_is_tool_refused_not_timeout(self):
        raw = ('rc=15 unless a rule covers them. If a rule is ALREADY in place, run agy-doctor to verify it parses.\n'
               'AGY_SIGNAL {"status":"PERMISSION_DENIED","reason":"agy denied a permissioned tool in headless"}')
        self.assertEqual(failure_kind(raw), "tool_refused")
        self.assertIn("отказал в инструменте", engine_stopped_text(7, raw))
        self.assertEqual(failure_kind("timeout after 240s"), "timeout")

    def test_agy_permission_denied_is_not_retried(self):
        calls = []

        def runner(cmd, stdin_text, timeout, env=None, cwd=None):
            calls.append(1)
            return {"rc": 15, "stdout": "", "timeout": False, "seconds": 5.0, "cwd": "/tmp/x",
                    "stderr": 'run agy-doctor\nAGY_SIGNAL {"status":"PERMISSION_DENIED","reason":"denied: command"}'}
        os.environ.pop("GEOLAB_NO_LIVE", None)
        import tempfile
        tmp = tempfile.mkdtemp()
        saved = os.environ.get("GEOLAB_RUNS")
        os.environ["GEOLAB_RUNS"] = os.path.join(tmp, "runs.jsonl")
        try:
            eng = gemini_agy.GeminiAgyEngine(runner=runner, retries=1)
            if getattr(eng, "mode", None) == "stream":
                eng.mode = "print"
            res = eng.ask("Meetingraum Wien jetzt buchen")
        finally:
            os.environ["GEOLAB_NO_LIVE"] = "1"
            if saved is None:
                os.environ.pop("GEOLAB_RUNS", None)
            else:
                os.environ["GEOLAB_RUNS"] = saved
        self.assertFalse(res["ok"])
        self.assertEqual(len(calls), 1)


if __name__ == "__main__":
    unittest.main()
