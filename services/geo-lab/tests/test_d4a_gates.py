"""D4a: human gates (confirm, plan, approve, run refusals), queue with statuses, the 12.4 derivation rule,
reader wording of engine failures, and the dry rehearsal of the six stages on the mock engine.
No model calls (GEOLAB_NO_LIVE=1, temp data root and runs.jsonl)."""
import contextlib
import io
import json
import os
import unittest
from pathlib import Path

os.environ["GEOLAB_NO_LIVE"] = "1"

from geolab import gates, pipeline  # noqa: E402
from geolab.cli import main as cli_main  # noqa: E402
from geolab.engines.base import make_result  # noqa: E402
from geolab.runner import build_queue, reader_plan, run_queue  # noqa: E402
from geolab.store import derive_status  # noqa: E402
from tests.test_b1_core import B1Env  # noqa: E402

QT = {"p01": "open_search", "p02": "ranking", "p03": "condition", "p04": "open_search", "p05": "purchase",
      "p06": "ranking", "p07": "comparison", "p08": "single_choice"}


def alternatives_fixture():
    def alt(i, name, url, status="proposed"):
        return {"offer_id": f"alt-0{i}", "name": name, "aliases": [], "url": url, "final_url": url,
                "domain": url.split("/")[2], "facts": {"price": "20-30 EUR/day"},
                "page_phrases": [{"text": "Day pass", "url": url}], "basis": "Day pass for freelancers",
                "basis_url": url, "verified_by": "manual", "fetch_status": "fixture", "status": status,
                "decided_by": None, "decided_at": None, "decision_note": None}
    return {"version": 1, "offer_id": "offer",
            "search": {"adapter": "manual", "queries": ["coworking day pass Vienna"], "ts": "2026-12-13T05:00:00+01:00"},
            "alternatives": [alt(1, "Loftwerk Coworking", "https://loftwerk.example/daypass"),
                             alt(2, "Donaukanal Workspace", "https://donaukanal-workspace.example/day"),
                             alt(3, "Café Mélange am Ring", "https://cafe-melange.example/")]}


def make_draft(store, name="hive", with_alts=True) -> Path:
    offer, jobs, prompts, _ = pipeline.mock_offer_and_prompts()
    offer = dict(offer, requested_url="https://hivedesk.example/", final_url="https://hivedesk.example/",
                 page_phrases=[{"id": "ph1", "text": "Day pass 25 EUR", "url": "https://hivedesk.example/prices",
                                "criterion": "price"}],
                 criteria=[{"id": "cr1", "name": "price", "value": "25 EUR", "phrase_id": "ph1"}])
    for p in prompts["prompts"]:
        p["question_type"] = QT[p["id"]]
        p["branded"] = p["family"] != "non_branded"
    d = store.root / "drafts" / name
    d.mkdir(parents=True)
    for n, obj in (("offer", offer), ("jobs", jobs), ("prompts", prompts)):
        (d / f"{n}.json").write_text(json.dumps(obj, ensure_ascii=False), encoding="utf-8")
    if with_alts:
        (d / "alternatives.json").write_text(json.dumps(alternatives_fixture(), ensure_ascii=False), encoding="utf-8")
    return d


def cli(*argv):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        rc = cli_main(list(argv))
    return rc, out.getvalue(), err.getvalue()


def confirm_ok(d, mode="auto:test"):
    return cli("confirm", str(d), "--by", "test", "--mode", mode, "--market", "yes", "--offer", "yes",
               "--phrases", "yes", "--accept", "alt-01,alt-02", "--reject", "alt-03")


class TestConfirm(B1Env):
    def test_review_page_without_decisions(self):
        d = make_draft(self.store)
        rc, out, _ = cli("confirm", str(d))
        self.assertEqual(rc, 0)
        self.assertTrue((d / "review.html").exists())
        self.assertFalse((d / "confirmation.json").exists())
        for s in ("РЫНОК", "Hive Desk Wien", "запрошенный URL: https://hivedesk.example/", "«Day pass 25 EUR»",
                  "[alt-01] Loftwerk Coworking", "https://loftwerk.example/daypass", "статус: proposed",
                  "основание: «Day pass for freelancers»"):
            self.assertIn(s, out)
        html = (d / "review.html").read_text(encoding="utf-8")
        self.assertIn("Loftwerk Coworking", html)
        self.assertIn("https://donaukanal-workspace.example/day", html)

    def test_confirm_records_and_hash(self):
        d = make_draft(self.store)
        rc, out, err = confirm_ok(d)
        self.assertEqual(rc, 0, err)
        conf = json.loads((d / "confirmation.json").read_text())
        self.assertEqual(conf["items"], {"market": True, "offer": True, "page_phrases": True, "alternatives": True})
        self.assertEqual(conf["mode"], "auto:test")
        self.assertEqual(conf["mode_label"], "подтверждено автоматически (тест)")
        alts = json.loads((d / "alternatives.json").read_text())
        self.assertEqual([a["status"] for a in alts["alternatives"]], ["confirmed", "confirmed", "rejected"])
        self.assertEqual(alts["alternatives"][0]["decided_by"], "test")
        self.assertEqual(conf["alternatives_hash"], gates.alternatives_hash(alts)[0])
        self.assertEqual(gates.confirmation_problems(d), [])
        # finalise_branded (D3a) called when present
        self.assertIn(conf.get("finalise_branded", {}).get("status"), ("done", "skipped"))

    def test_every_alternative_must_be_decided(self):
        d = make_draft(self.store)
        rc, _, err = cli("confirm", str(d), "--by", "t", "--mode", "person", "--market", "yes", "--offer", "yes",
                         "--phrases", "yes", "--accept", "alt-01")
        self.assertEqual(rc, 2)
        self.assertIn("still proposed: alt-02, alt-03", err)
        self.assertFalse((d / "confirmation.json").exists())

    def test_unknown_id_and_bad_mode_refused(self):
        d = make_draft(self.store)
        rc, _, err = cli("confirm", str(d), "--by", "t", "--mode", "person", "--market", "yes", "--offer", "yes",
                         "--phrases", "yes", "--accept", "alt-01,alt-02,alt-09", "--reject", "alt-03")
        self.assertEqual(rc, 2)
        self.assertIn("alt-09", err)
        with self.assertRaises(gates.GateError):
            gates.confirm(d, "t", "robot", "yes", "yes", "yes", "alt-01,alt-02", "alt-03")

    def test_partial_decision_flags_refused(self):
        d = make_draft(self.store)
        rc, _, err = cli("confirm", str(d), "--by", "t", "--accept", "alt-01")
        self.assertEqual(rc, 2)
        self.assertIn("--mode", err)


class TestPlan(B1Env):
    def test_plan_version_and_hash(self):
        d = make_draft(self.store)
        rc, out, err = cli("plan", str(d), "--engines", "mock", "--base-reps", "2", "--stability-prompts", "2",
                           "--stability-reps", "2")
        self.assertEqual(rc, 0, err)
        pv = json.loads((d / "plan_version.json").read_text())
        self.assertEqual(pv["version"], 1)
        for k in ("plan_id", "preset", "engines", "prompt_ids", "prompts_hash", "base_reps", "stability", "checks",
                  "expected", "content_hash", "created_at"):
            self.assertIn(k, pv)
        for k in ("calls_base", "calls_stability", "calls_total", "seconds", "cost_note", "halfwidth_prompts",
                  "halfwidth_note"):
            self.assertIn(k, pv["expected"])
        self.assertEqual(pv["expected"]["calls_base"], 16)
        self.assertEqual(pv["expected"]["calls_stability"], 4)
        self.assertEqual(len(pv["stability"]["prompt_ids"]), 2)
        self.assertTrue(all(p not in ("p07", "p08") for p in pv["stability"]["prompt_ids"]))
        self.assertTrue((d / "plan.html").exists())
        self.assertIn("ТИП comparison (брендовый тип", out)
        self.assertIn("правило большого пальца", out)
        # same content -> same version
        cli("plan", str(d), "--engines", "mock", "--base-reps", "2", "--stability-prompts", "2", "--stability-reps", "2")
        self.assertEqual(json.loads((d / "plan_version.json").read_text())["version"], 1)
        # change of reps -> version 2, old one archived
        cli("plan", str(d), "--engines", "mock", "--base-reps", "3", "--stability-prompts", "2", "--stability-reps", "2")
        pv2 = json.loads((d / "plan_version.json").read_text())
        self.assertEqual(pv2["version"], 2)
        self.assertNotEqual(pv2["content_hash"], pv["content_hash"])
        self.assertTrue((d / "plan_versions" / "v1.json").exists())

    def test_budget_cuts_questions_keeps_types(self):
        d = make_draft(self.store)
        pv = gates.make_plan(d, engines="mock,mock-b", base_reps=2, stability_prompts=1, stability_reps=2,
                             budget_calls=20)
        self.assertLessEqual(pv["expected"]["calls_total"], 20)
        self.assertTrue(pv["dropped_for_budget"])
        self.assertGreaterEqual(len(pv["question_types"]), 4)

    def test_fedor_full_preset(self):
        d = make_draft(self.store)
        pv = gates.make_plan(d, preset="fedor_full", engines="mock")
        self.assertEqual(pv["base_reps"], 3)
        self.assertEqual(pv["stability"]["extra_reps"], 3)
        self.assertIn("864", pv["fedor_full_target"]["note"])


class TestRunRefusals(B1Env):
    def refused(self, d, needle):
        rc, out, err = cli("run", str(d))
        self.assertEqual(rc, 6, out + err)
        self.assertIn("geolab run отказался", err)
        self.assertIn(needle, err)
        self.assertEqual(self.store.list_measurements(), [])
        return err

    def plan(self, d):
        return gates.make_plan(d, engines="mock", base_reps=1, stability_prompts=1, stability_reps=1)

    def test_no_confirmation(self):
        d = make_draft(self.store)
        self.plan(d)
        gates.approve(d, "t", "auto:test")
        self.refused(d, "нет подтверждения")

    def test_negative_confirmation(self):
        d = make_draft(self.store)
        gates.confirm(d, "t", "person", "no", "yes", "yes", "alt-01,alt-02", "alt-03")
        self.plan(d)
        gates.approve(d, "t", "person")
        self.refused(d, "подтверждение отрицательное по пунктам: market")

    def test_stale_confirmation_after_alternatives_change(self):
        d = make_draft(self.store)
        confirm_ok(d)
        self.plan(d)
        gates.approve(d, "t", "auto:test")
        alts = json.loads((d / "alternatives.json").read_text())
        alts["alternatives"][0]["url"] = "https://loftwerk.example/other"
        (d / "alternatives.json").write_text(json.dumps(alts))
        self.refused(d, "подтверждение устарело")

    def test_alternative_still_proposed(self):
        d = make_draft(self.store)
        confirm_ok(d)
        self.plan(d)
        gates.approve(d, "t", "auto:test")
        alts = json.loads((d / "alternatives.json").read_text())
        alts["alternatives"].append(dict(alts["alternatives"][0], offer_id="alt-04", status="proposed"))
        (d / "alternatives.json").write_text(json.dumps(alts))
        err = self.refused(d, "альтернативы ещё в статусе proposed: alt-04")
        self.assertIn("подтверждение устарело", err)

    def test_no_plan(self):
        d = make_draft(self.store)
        confirm_ok(d)
        self.refused(d, "нет версии плана")

    def test_no_approval(self):
        d = make_draft(self.store)
        confirm_ok(d)
        self.plan(d)
        self.refused(d, "не одобрена")

    def test_approval_of_older_version_does_not_count(self):
        d = make_draft(self.store)
        confirm_ok(d)
        self.plan(d)
        gates.approve(d, "t", "auto:test")
        gates.make_plan(d, engines="mock", base_reps=2, stability_prompts=1, stability_reps=1)
        self.refused(d, "версия плана 2")

    def test_texts_changed_after_plan(self):
        d = make_draft(self.store)
        confirm_ok(d)
        self.plan(d)
        gates.approve(d, "t", "auto:test")
        pr = json.loads((d / "prompts.json").read_text())
        pr["prompts"][0]["text"] += " (edited)"
        (d / "prompts.json").write_text(json.dumps(pr))
        self.refused(d, "тексты вопросов изменились")
        with self.assertRaises(gates.GateError):
            gates.approve(d, "t", "auto:test")


class FakeEngine:
    """Returns the adapter statuses of 12.4 by prompt id; optional crash or budget stop."""
    def __init__(self, name="fake", plan=None, stop_after=None):
        self.name, self.model, self.live = name, "fake-1", False
        self.plan = plan or {}
        self.calls = 0
        self.stop_after = stop_after

    def ask(self, prompt_text, **ctx):
        from geolab import budget
        self.calls += 1
        if self.stop_after is not None and self.calls > self.stop_after:
            raise budget.BudgetExceeded("cap")
        how = self.plan.get(ctx["prompt_id"], "answered")
        if how == "crash":
            raise RuntimeError("rc=1 You've hit your 5-hour limit")
        r = make_result(self.name, self.model, prompt_text, f"answer to {prompt_text}", ok=how != "collection_error",
                        error="boom" if how == "collection_error" else None)
        if how in ("no_ai_block", "links_not_extracted"):
            r["status"] = how
            r["ok"] = how == "links_not_extracted"
            r["surface"], r["collector"] = "consumer_web", "apify:kaleidoscopelabs"
        return r


class TestQueue(B1Env):
    prompts = [{"id": f"q{i}", "text": f"question {i}", "family": "non_branded"} for i in range(1, 5)]

    def test_build_queue_sets_and_ids(self):
        items = build_queue(["q1", "q2"], ["a", "b"], 2, ["q1"], 2)
        self.assertEqual(len(items), 2 * 2 * 2 + 1 * 2 * 2)
        self.assertEqual(len({i["attempt_id"] for i in items}), len(items))
        stab = [i for i in items if i["set"] == "stability"]
        self.assertEqual(sorted({i["rep"] for i in stab}), [3, 4])

    def test_statuses_surface_collector_and_resume(self):
        mid = self.store.new_measurement("fake")
        items = build_queue([p["id"] for p in self.prompts], ["fake"], 1)
        eng = FakeEngine(plan={"q1": "answered", "q2": "no_ai_block", "q3": "links_not_extracted", "q4": "crash"})
        with contextlib.redirect_stderr(io.StringIO()):
            q = run_queue(self.store, mid, self.prompts, items, {}, {"fake": eng})
        st = {i["prompt_id"]: i["status"] for i in q["items"]}
        self.assertEqual(st, {"q1": "answered", "q2": "no_ai_block", "q3": "links_not_extracted", "q4": "collection_error"})
        a3 = self.store.read_answer(mid, "a-fake-q3-r1")
        self.assertTrue(a3["ok"])
        self.assertEqual((a3["surface"], a3["collector"], a3["set"]), ("consumer_web", "apify:kaleidoscopelabs", "base"))
        self.assertFalse(self.store.read_answer(mid, "a-fake-q2-r1")["ok"])
        a4 = self.store.read_answer(mid, "a-fake-q4-r1")
        # S-B2 (E2): the answer keeps a category and a reader sentence; the raw error is operator-only
        self.assertEqual(a4["error_kind"], "quota")
        self.assertNotIn("5-hour limit", json.dumps(a4))
        self.assertNotIn("5-hour limit", self.store.answer_path(mid, "a-fake-q4-r1").read_text())
        self.assertTrue(any("5-hour limit" in str(r.get("error_raw")) for r in self.store.read_operator_log(mid)))
        self.assertEqual(json.loads(self.store.path(mid, "queue").read_text())["counts"]["collection_error"], 1)
        # resume: only the collection_error is asked again
        eng2 = FakeEngine()
        with contextlib.redirect_stderr(io.StringIO()):
            q = run_queue(self.store, mid, self.prompts, build_queue([p["id"] for p in self.prompts], ["fake"], 1),
                          {}, {"fake": eng2})
        self.assertEqual(eng2.calls, 1)
        self.assertEqual(q["counts"]["collection_error"], 0)

    def test_interrupted_run_leaves_not_finished_and_next_run_picks_up(self):
        mid = self.store.new_measurement("fake")
        ids = [p["id"] for p in self.prompts]
        with contextlib.redirect_stderr(io.StringIO()):
            q = run_queue(self.store, mid, self.prompts, build_queue(ids, ["fake"], 2), {},
                          {"fake": FakeEngine(stop_after=3)})
        self.assertEqual(q["stop_reason"], "budget")
        self.assertEqual(q["counts"]["answered"], 3)
        self.assertEqual(q["counts"]["not_finished"], 5)
        nf = [a for a in self.store.iter_answers(mid) if a.get("status") == "not_finished"]
        self.assertEqual(len(nf), 5)
        self.assertTrue(all(not a["ok"] for a in nf))
        eng = FakeEngine()
        with contextlib.redirect_stderr(io.StringIO()):
            q = run_queue(self.store, mid, self.prompts, build_queue(ids, ["fake"], 2), {}, {"fake": eng})
        self.assertEqual(eng.calls, 5)
        self.assertEqual(q["counts"]["answered"], 8)
        self.assertEqual(q["stop_reason"], "queue_done")


class TestDerivationAndWording(unittest.TestCase):
    def test_old_answers_read_by_rule(self):
        a = derive_status({"answer_id": "x", "engine": "gemini", "ok": True})
        self.assertEqual((a["status"], a["set"], a["surface"], a["collector"], a["ok"]),
                         ("answered", "base", "cli", "agy", True))
        b = derive_status({"answer_id": "y", "engine": "claude-cli", "ok": False})
        self.assertEqual((b["status"], b["ok"], b["collector"]), ("collection_error", False, "claude-cli"))
        c = derive_status({"answer_id": "z", "engine": "x", "ok": True, "status": "no_ai_block"})
        self.assertFalse(c["ok"])

    def test_reader_plan_hides_raw_errors(self):
        plan = {"stop_reason": "engine_errors",
                "engines_stopped": {"claude-cli": "7 failed answers in this run (last: rc=1 You've hit your 5-hour "
                                                  "limit · resets 12:20am (Europe/Vienna) · out of usage credits)"},
                "waves": [{"wave": 1, "stop_reason": "engine_errors",
                           "engines_stopped": {"claude-cli": "7 failed answers (last: rc=1 limit)"}},
                          {"wave": 2, "stop_reason": "budget", "engines_stopped": {}}]}
        out, changed = reader_plan(json.loads(json.dumps(plan)))
        self.assertTrue(changed)
        txt = json.dumps(out, ensure_ascii=False)
        self.assertNotIn("5-hour", txt)
        self.assertNotIn("Europe/Vienna", txt)
        self.assertEqual(out["stop_reason_code"], "engine_errors")  # code kept
        self.assertIn("добрана волнами 2", out["stop_reason_text"])
        self.assertEqual(out["stop_reason"], out["stop_reason_text"])  # finished multi-wave: reader text
        self.assertEqual(out["waves"][1]["stop_reason"], "budget")  # wave codes stay codes
        single, _ = reader_plan({"stop_reason": "engine_errors"})
        self.assertEqual(single["stop_reason"], "engine_errors")
        self.assertIn("лимит подписки", out["engines_stopped"]["claude-cli"])
        self.assertFalse(reader_plan(out)[1])


class TestRehearsal(B1Env):
    """Dry rehearsal of Fedor's six stages on the mock engine in a scratch data folder."""

    def test_six_stages_end_to_end(self):
        d = make_draft(self.store, with_alts=False)
        # stage 1 is the draft (offer.json with requested/final URL and page phrases)
        # stage 2: alternatives from a manual list (D3a run_for_draft without network) or the fixture
        try:
            from geolab import alternatives as alt_mod
            doc = alt_mod.run_for_draft(d, adapter="manual", manual_urls=[a["url"] for a in alternatives_fixture()["alternatives"]],
                                        fetch=lambda url, timeout=15: {"status": 404, "final_url": url, "headers": {}, "text": ""},
                                        max_calls=0)
            if len(doc.get("alternatives") or []) != 3:
                raise ValueError("manual list not taken")
        except Exception:
            (d / "alternatives.json").write_text(json.dumps(alternatives_fixture()), encoding="utf-8")
        ids = [a["offer_id"] for a in json.loads((d / "alternatives.json").read_text())["alternatives"]]
        # gate 1
        rc, out, err = cli("confirm", str(d), "--by", "rehearsal", "--mode", "auto:test", "--market", "yes",
                           "--offer", "yes", "--phrases", "yes", "--accept", ",".join(ids[:2]),
                           "--reject", ",".join(ids[2:]))
        self.assertEqual(rc, 0, err)
        # stage 3: plan
        rc, out, err = cli("plan", str(d), "--engines", "mock", "--base-reps", "2", "--stability-prompts", "2",
                           "--stability-reps", "2")
        self.assertEqual(rc, 0, err)
        # refused run (no approval yet)
        rc, out, err = cli("run", str(d))
        self.assertEqual(rc, 6)
        self.assertIn("не одобрена", err)
        # gate 2
        rc, out, err = cli("approve", str(d), "--by", "rehearsal", "--mode", "auto:test")
        self.assertEqual(rc, 0, err)
        # stage 4
        rc, out, err = cli("run", str(d))
        self.assertEqual(rc, 0, err)
        mid = out.splitlines()[0].strip()
        self.assertIn("planned 20 (base 16, stability 4)", out)
        for f in ("alternatives.json", "confirmation.json", "plan_version.json", "approvals.json", "gates.json",
                  "queue.json"):
            self.assertTrue(self.store.path(mid, f).exists(), f)
        self.assertEqual(json.loads(self.store.path(mid, "gates.json").read_text())["label"],
                         "подтверждено автоматически (тест)")
        a = self.store.read_answer(mid, "a-mock-p01-r1")
        self.assertEqual((a["status"], a["set"], a["collector"]), ("answered", "base", "fixture"))
        # run again: nothing re-asked, same measurement
        rc, out2, _ = cli("run", str(d))
        self.assertEqual(out2.splitlines()[0].strip(), mid)
        # stage 5: facts with the rule fallback (no model)
        rc, out, err = cli("facts", mid)
        self.assertIn(rc, (0, 4), err)
        # stage 6: analyse
        rc, out, err = cli("analyse", mid)
        self.assertEqual(rc, 0, err)
        m = json.loads(self.store.path(mid, "metrics").read_text())
        fun = (m.get("funnel") or {}).get("overall")
        if fun is not None:
            self.assertEqual(fun["planned"], 20)
            self.assertEqual(fun["received"], 20)
            self.assertEqual(fun["base"], 16)
            self.assertEqual(fun["stability"], 4)
            self.assertEqual(fun["not_finished"], 0)
            self.assertEqual(fun["collection_error"], 0)
            if self.store.path(mid, "facts").exists():
                self.assertGreater(fun["labelled"], 0)
        self.assertEqual(m["n_answers"], 12)  # base non-branded only: 6 prompts x 2 reps
        extra = json.loads(self.store.path(mid, "recommendations_extra").read_text())
        self.assertEqual(set(extra), {"dont_first", "notes"})
        from geolab import budget
        self.assertEqual(budget.read_runs(), [])


if __name__ == "__main__":
    unittest.main()
