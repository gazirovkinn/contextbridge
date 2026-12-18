"""C1 round 3 (engine room, continued from B1): waves, hold-out re-run kept out of demo, labels, comparator rule,
caveats, frozen prompt set in the report, MCP over stdio on a saved fixture. No model calls."""
import re
import contextlib
import importlib.util
import io
import json
import os
import unittest

os.environ["GEOLAB_NO_LIVE"] = "1"

from geolab import pipeline  # noqa: E402
from geolab.cli import main as cli_main, find_demo_measurement  # noqa: E402
from geolab.runner import append_wave  # noqa: E402
from tests.test_b1_core import B1Env  # noqa: E402
from tests.test_b1_llm_runner import simple_outcome  # noqa: E402


def mock_measurement(store, budget=24):
    with contextlib.redirect_stderr(io.StringIO()):
        return pipeline.audit("https://hivedesk.example/", ["mock"], budget, mock=True, store=store,
                              analyse_after=False, retarget=False)


def new_prompts(store, mid, n=2):
    base = [p for p in store.read_json(mid, "prompts")["prompts"] if p.get("family") == "non_branded"][:n]
    return [dict(p, id=f"pw{i + 1}", text=p["text"] + " (wave)") for i, p in enumerate(base)]


class TestWaves(B1Env):
    def test_append_wave_records_and_resumes(self):
        mid = mock_measurement(self.store)
        before = sum(1 for a in self.store.iter_answers(mid) if a.get("ok"))
        newp = new_prompts(self.store, mid)
        with contextlib.redirect_stderr(io.StringIO()):
            plan = append_wave(self.store, mid, newp, ["mock"], reps=2, budget_calls=10, why="width",
                               outcome_fn=simple_outcome)
        waves = plan["waves"]
        self.assertEqual([w["wave"] for w in waves], [1, 2])
        self.assertEqual(waves[1]["prompt_ids"], ["pw1", "pw2"])
        self.assertEqual(waves[1]["ok_answers"], 4)
        self.assertEqual(waves[1]["why"], "width")
        self.assertFalse(waves[1]["adaptive"])
        after = sum(1 for a in self.store.iter_answers(mid) if a.get("ok"))
        self.assertEqual(after, before + 4)
        pr = self.store.read_json(mid, "prompts")["prompts"]
        self.assertEqual({p["id"]: p["wave"] for p in pr if p["id"].startswith("pw")}, {"pw1": 2, "pw2": 2})
        self.assertTrue(all(p.get("wave") == 1 for p in pr if not p["id"].startswith("pw")))
        # resume: same command, nothing re-asked, no duplicate prompts or waves
        with contextlib.redirect_stderr(io.StringIO()):
            plan = append_wave(self.store, mid, newp, ["mock"], reps=2, budget_calls=10, why="width",
                               outcome_fn=simple_outcome)
        self.assertEqual(sum(1 for a in self.store.iter_answers(mid) if a.get("ok")), after)
        self.assertEqual(len(plan["waves"]), 2)
        self.assertEqual(len([p for p in self.store.read_json(mid, "prompts")["prompts"] if p["id"] == "pw1"]), 1)

    def test_wave_budget_counts_only_wave_calls(self):
        mid = mock_measurement(self.store)
        with contextlib.redirect_stderr(io.StringIO()):
            plan = append_wave(self.store, mid, new_prompts(self.store, mid), ["mock"], reps=2, budget_calls=3,
                               outcome_fn=simple_outcome)
        self.assertEqual(plan["waves"][1]["ok_answers"], 3)

    def test_stopped_engine_of_wave_one_does_not_block_wave_two(self):
        mid = mock_measurement(self.store)
        plan = self.store.read_json(mid, "plan")
        plan["failures"], plan["engines_stopped"] = {"mock": 9}, {"mock": "limit hit"}
        self.store.write_json(mid, "plan", plan)
        with contextlib.redirect_stderr(io.StringIO()):
            plan = append_wave(self.store, mid, new_prompts(self.store, mid, 1), ["mock"], reps=1, budget_calls=5,
                               outcome_fn=simple_outcome)
        self.assertEqual(plan["waves"][0]["engines_stopped"], {"mock": "limit hit"})
        self.assertEqual(plan["waves"][1]["ok_answers"], 1)

    def test_rerun_is_separate_and_not_used_by_demo(self):
        mid = mock_measurement(self.store)
        off = self.store.read_json(mid, "offer")
        off["domain"] = "saii.at"
        self.store.write_json(mid, "offer", off)
        with contextlib.redirect_stderr(io.StringIO()), contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(cli_main(["rerun", mid, "--engines", "mock", "--reps", "1"]), 0)
        rid = out.getvalue().strip().splitlines()[-1]
        self.assertIn("holdout-rerun", rid)
        self.assertEqual(self.store.read_json(rid, "plan")["role"], "holdout_rerun")
        n_nb = len([p for p in self.store.read_json(mid, "prompts")["prompts"] if p.get("family") == "non_branded"])
        self.assertEqual(sum(1 for a in self.store.iter_answers(rid) if a.get("ok")), n_nb)
        self.assertEqual(find_demo_measurement(self.store, require="plan.json")[0], mid)
        self.assertEqual(self.store.latest_for_domain("saii.at"), mid)
        if importlib.util.find_spec("geolab.metrics") is not None:
            with contextlib.redirect_stderr(io.StringIO()):
                pipeline.analyse(mid, store=self.store, write_html=False, fetch=False)
                pipeline.analyse(rid, store=self.store, write_html=False, fetch=False)
            from geolab.cli import holdout_check
            h = holdout_check(self.store, rid)
            self.assertEqual(h["source"], mid)
            self.assertEqual(h["rows"][0]["engine"], "mock")
            self.assertIn(h["rows"][0]["covered"], (True, False))
            self.assertEqual(h["rerun_answers"], n_nb)


from geolab import schemas  # noqa: E402
from geolab.engines.base import answer_labels  # noqa: E402
from geolab.report import build_report, summary  # noqa: E402
from tests.test_b1_report_mcp import McpClient, seed_measurement  # noqa: E402


class TestLabels(unittest.TestCase):
    def test_labels_from_engine_meta(self):
        a = {"engine": "claude-cli", "model": "claude-x", "language": "de", "engine_meta": {"web_search": True}}
        self.assertEqual(answer_labels(a, {"market": {"country": "AT"}}),
                         {"engine": "claude-cli", "model": "claude-x", "web_search": "on", "web_search_used": True,
                          "locale": "de-AT", "surface": "cli"})
        b = {"engine": "claude-cli", "engine_meta": {"web_search": False, "web_search_available": True}}
        self.assertEqual((answer_labels(b)["web_search"], answer_labels(b)["web_search_used"]), ("on", False))
        g = {"engine": "gemini", "engine_meta": {"resolved_model": "G", "web_search": "likely: x"}, "language": "en"}
        lab = answer_labels(g, {})
        self.assertEqual((lab["model"], lab["surface"], lab["locale"]), ("G", "cli", "en"))
        self.assertTrue(lab["web_search"].startswith("on (likely"))
        self.assertEqual(answer_labels({"engine": "openai", "engine_meta": {"web_search": False}})["surface"], "api")
        self.assertEqual(answer_labels({"engine": "openai", "engine_meta": {"web_search": False}})["web_search"], "off")


@unittest.skipIf(importlib.util.find_spec("geolab.metrics") is None, "C2 modules missing")
class TestAnalyseLabelsAndReport(B1Env):
    def test_backfill_labels_frozen_set_failed_caveat(self):
        mid = mock_measurement(self.store)
        # one old-style answer without labels and one failed answer
        a = next(a for a in self.store.iter_answers(mid) if a.get("ok"))
        a.pop("labels", None)
        raw = a["raw_text"]
        self.store.save_answer(mid, a)
        self.store.save_answer(mid, {"answer_id": "a-mock-p01-r9", "measurement_id": mid, "prompt_id": a["prompt_id"],
                                     "rep": 9, "engine": "mock", "ok": False, "error": "rc=1 limit", "raw_text": ""})
        with contextlib.redirect_stderr(io.StringIO()):
            rep = pipeline.analyse(mid, store=self.store, llm=None, write_html=False, fetch=False)
        self.assertEqual(self.store.read_answer(mid, a["answer_id"])["raw_text"], raw)
        parsed = {p["answer_id"]: p for p in self.store.iter_parsed(mid)}
        self.assertEqual(parsed[a["answer_id"]]["labels"]["engine"], "mock")
        self.assertNotIn("a-mock-p01-r9", parsed)
        self.assertTrue(rep["labels"])
        self.assertIn("surface", rep["full"]["metrics"].get("measurement_labels") or rep["labels"])
        fps = rep["full"]["frozen_prompt_set"]
        self.assertEqual(len(fps), len(self.store.read_json(mid, "prompts")["prompts"]))
        self.assertTrue(all({"id", "family", "intent_id", "language", "axis", "wave"} <= set(p) for p in fps))
        self.assertTrue(any(re.search(r"Не получено 1 из \d+ запрошенных ответов", c) and "mock: 1" in c  # P2 wording
                            for c in rep["caveats"]))
        self.assertEqual(rep["full"]["failed_answers"][0]["answer_id"], "a-mock-p01-r9")
        self.assertTrue(rep["full"]["sample_statement"])
        self.assertIn("mock", rep["headline"]["by_engine"])
        self.assertIn("verdict", rep["headline"]["by_engine"]["mock"]["mention_rate"])
        self.assertEqual(schemas.validate("report", rep), [])
        for c in ("Ответы получены от моделей через CLI/API",):
            self.assertTrue(any(x.startswith(c) for x in rep["caveats"]))


@unittest.skipIf(importlib.util.find_spec("geolab.judge") is None, "C2 judge missing")
class TestJudgeReuse(B1Env):
    def test_earlier_model_judgements_reused_without_calls(self):
        from geolab import judge, parser
        mid = mock_measurement(self.store)
        offer = self.store.read_json(mid, "offer")
        prompts = self.store.read_json(mid, "prompts")["prompts"]
        answers = [a for a in self.store.iter_answers(mid) if a.get("ok")]
        parsed = [parser.parse_answer(a, offer) for a in answers]
        for q in parsed:  # pretend an earlier analysis judged every answer with the model
            self.store.save_parsed(mid, dict(q, judged_by="llm", sentiment=0.5, sentiment_label="positive",
                                             offer_facts=[{"text": "old fact", "status": "correct"}]))
        calls = []

        def llm(*a, **k):
            calls.append(a[0])
            raise RuntimeError("must not be called")
        out = pipeline.judge_with_reuse(judge, self.store, mid, answers, parsed, offer, prompts, llm)
        self.assertEqual(calls, [])
        self.assertTrue(all(q["judged_by"] == "llm" for q in out))
        self.assertTrue(all(q["offer_facts"][0]["text"] == "old fact" for q in out))
        self.assertTrue(all(q["sentiment"] is None for q in out if not q.get("offer_mentioned")))
        self.assertIn("reused", out[0]["judge_note"])


class TestMigrateEntities(unittest.TestCase):
    """D4a 13.12: the C1 workaround sanitize_entities is gone (D2 fixed entities.canon); stored entities are
    migrated to the new keys instead."""
    def test_generic_keys_removed_c1_drops_restored(self):
        from geolab import entities as E
        ents = {"entities": [
            {"id": "e1", "name": "AI Factory Hub", "type": "direct", "keys": ["ai", "ai factory hub"], "aliases": ["AI", "AI Factory Hub"]},
            {"id": "e2", "name": "TU Wien", "type": "direct", "keys": ["tu", "tu caiml"], "aliases": []},
            {"id": "e3", "name": "Ort", "type": "direct", "keys": ["ort"], "aliases": []},
            {"id": "e4", "name": "SAII", "type": "offer", "keys": ["ai"], "aliases": []}],
            "dropped": [{"name": "AI Austria", "keys": [], "reason": "canonical name 'ai' is a generic word (C1 sanitize)",
                         "entity": {"id": "e5", "name": "AI Austria", "type": "direct", "keys": ["ai"], "aliases": []}}],
            "sanitized_by_c1": {"x": 1}}
        out = pipeline.migrate_entities(ents, E)
        by = {e["name"]: e for e in out["entities"]}
        self.assertEqual(by["AI Factory Hub"]["keys"], ["ai factory hub"])
        self.assertEqual(by["AI Factory Hub"]["aliases"], ["AI Factory Hub"])
        self.assertIn("tu", by["TU Wien"]["keys"])
        self.assertEqual(by["AI Austria"]["keys"], ["ai austria"])
        self.assertNotIn("Ort", by)
        self.assertEqual(by["SAII"]["keys"], ["ai"])
        self.assertNotIn("sanitized_by_c1", out)
        self.assertEqual(out["migrated_to_canon_d2"]["restored_from_c1_sanitize"], ["AI Austria"])
        again = pipeline.migrate_entities(out, E)
        self.assertEqual(again["entities"], out["entities"])
        self.assertFalse(hasattr(pipeline, "sanitize_entities"))
        self.assertFalse(hasattr(pipeline, "metrics_for_gaps"))


class TestComparator(B1Env):
    def parsed(self):
        mid = mock_measurement(self.store)
        from geolab import parser
        offer = self.store.read_json(mid, "offer")
        return [parser.parse_answer(a, offer) for a in self.store.iter_answers(mid) if a.get("ok")], offer

    def test_model_typed_rule_picks_same_kind(self):
        parsed, offer = self.parsed()
        _, info0 = pipeline.pick_comparator(parsed, offer, llm=None)
        names = [c["name"] for c in info0["candidates"]]
        self.assertEqual(info0["rule"], pipeline.COMPARATOR_RULE_FALLBACK)
        calls = []

        def typing(purpose, prompt, schema_hint="", **kw):
            calls.append(purpose)
            # the most mentioned candidate is declared a source, the second is of the offer's own kind
            return {"entities": [{"name": names[0], "same_kind": False, "role": "source"},
                                 {"name": names[1], "same_kind": True, "role": "competitor", "kind": "coworking"}]}
        ent, info = pipeline.pick_comparator(parsed, offer, llm=typing)
        self.assertEqual(calls, ["comparator_typing"])
        self.assertEqual(ent["name"], names[1])
        self.assertEqual(info["rule"], pipeline.COMPARATOR_RULE_MODEL)
        self.assertEqual(info["kind"], "coworking")

    def test_lookalike_excluded_and_fallback_on_error(self):
        parsed, offer = self.parsed()
        _, info0 = pipeline.pick_comparator(parsed, offer)
        top = info0["candidates"][0]["name"]
        offer = dict(offer, lookalikes=[top])

        def broken(*a, **k):
            raise RuntimeError("no model")
        ent, info = pipeline.pick_comparator(parsed, offer, llm=broken)
        self.assertNotEqual(ent["name"], top)
        self.assertEqual(info["rule"], pipeline.COMPARATOR_RULE_FALLBACK)
        self.assertIn("no model", info["typing_error"])

    def test_old_rule_comparison_label(self):
        from geolab.report import comparison_label
        lab = comparison_label({"retarget": {"applied": True, "to": "TU Wien", "method": "rules-only"}}, {})
        self.assertEqual(lab["label"], "against an indirect alternative (a university), comparator chosen by a "
                                       "rule that has since been fixed")
        lab2 = comparison_label({"retarget": {"applied": True, "to": "X Club", "rule_version": 2,
                                              "method": pipeline.COMPARATOR_RULE_MODEL, "comparator_kind": "club"}}, {})
        self.assertFalse(lab2["rule_fixed"])


class TestMcpFixture(B1Env):
    def test_all_four_tools_on_saved_saii_fixture(self):
        mid, _, _ = seed_measurement(self.store, domain="saii.at", engine="claude-cli")
        rep = build_report(self.store, mid)
        self.assertIn("headline", rep)
        c = McpClient(dict(os.environ))
        self.addCleanup(c.close)
        c.send("initialize", {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "t", "version": "0"}})
        c.send("notifications/initialized", notify=True)
        _, out = c.call("geo_audit", {"url": "https://saii.at", "depth": "quick"})
        self.assertEqual(out["status"], "done")
        _, st = c.call("geo_status", {"job_id": out["job_id"]})
        self.assertEqual(st["status"], "done")
        _, s = c.call("geo_report", {"job_id": out["job_id"], "detail": "summary"})
        self.assertEqual(schemas.validate("contract_report", s), [])
        for k in ("job_id", "offer", "measured_at", "engines", "sample", "scores", "competitors", "top_gaps", "caveats"):
            self.assertIn(k, s)
        self.assertIn("claude-cli", s["headline"]["by_engine"])
        self.assertIn("verdicts", s["headline"])
        self.assertIn("labels", s)
        _, f = c.call("geo_report", {"job_id": out["job_id"], "detail": "full"})
        self.assertEqual(f["full"]["measurement_id"], mid)
        _, r = c.call("geo_recommend", {"job_id": out["job_id"], "max": 1})
        self.assertEqual(len(r["recommendations"]), 1)

    def test_demo_prints_per_engine_headline_without_model_calls(self):
        from geolab import budget
        seed_measurement(self.store, domain="saii.at", engine="claude-cli")
        with contextlib.redirect_stdout(io.StringIO()) as out, contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(cli_main(["demo"]), 0)
        txt = out.getvalue()
        self.assertIn("report.html", txt)
        # new headline (D4b render_headline_text): per engine "named in k of n"; old lines as fallback
        self.assertTrue("из 6 ответов" in txt or ("по движкам" in txt and "вердикт" in txt), txt)
        self.assertNotIn("mock fallback", txt)
        self.assertEqual(budget.read_runs(), [])

    def test_reconcile_command_puts_rows_in_report(self):
        from pathlib import Path
        mid, _, _ = seed_measurement(self.store, domain="saii.at", engine="claude-cli")
        csv = Path(__file__).resolve().parent / "fixtures" / "b3" / "otterly_export.csv"
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(cli_main(["reconcile", mid, str(csv), "--kind", "otterly",
                                       "--label", "fixture: invented numbers"]), 0)
        rep = self.store.read_json(mid, "report")
        self.assertTrue(rep["full"]["reconcile"]["rows"])
        self.assertEqual(rep["full"]["reconcile"]["label"], "fixture: invented numbers")

    def test_agent_card_skills(self):
        from pathlib import Path
        card = json.loads((Path(__file__).resolve().parents[1] / "mcp" / "agent-card.json").read_text())
        self.assertEqual({s["id"] for s in card["skills"]}, {"geo_audit", "geo_recommend"})
        for k in ("name", "description", "version", "capabilities"):
            self.assertIn(k, card)
        # A2A v1.0 shape (D4b, round 13.12): the url sits in supportedInterfaces
        self.assertTrue("url" in card or any(i.get("url") for i in card.get("supportedInterfaces") or []))


if __name__ == "__main__":
    unittest.main()
