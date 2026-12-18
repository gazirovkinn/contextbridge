"""D4b: report object (DESIGN 12.7): headline_v2, render_headline_text, full.rows, funnel, facts, gates, sanitised
client text, at most 5 client caveats, results-first order, claim_checks. No model calls."""
import json
import os
import unittest
from pathlib import Path

os.environ["GEOLAB_NO_LIVE"] = "1"

from geolab import report as R  # noqa: E402
from geolab.store import Store  # noqa: E402
from tests.test_b1_core import B1Env  # noqa: E402
from tests.test_b1_report_mcp import metric, seed_measurement  # noqa: E402

PROJECT = Path(__file__).resolve().parents[1]
FIX = PROJECT / "tests" / "fixtures" / "d4b"
SAII = "m-saii-at-20261212-200050"
# real strings from the SAII measurement (answers/*.json "error", plan.json engines_stopped)
REAL_ERRORS = [
    "rc=1 You've hit your 5-hour limit · resets 12:20am (Europe/Vienna) · out of usage credits",
    'rc=15 unless a rule covers them. If a rule is ALREADY in place, run agy-doctor to verify it parses.\nAGY_SIGNAL '
    '{"status":"PERMISSION_DENIED","reason":"agy denied a permissioned tool in headless (denied: command) — add a '
    'permissions.allow rule or pass --yolo","model":"Gemini 4 Hydrogen (High)","retry',
    "7 failed answers in this run (last: rc=1 You've hit your 5-hour limit · resets 12:20am (Europe/Vienna) · out of usage credits)",
]
OLD_ISOLATION = ("Изоляция claude-cli неполная: инструменты (кроме веб-поиска), MCP, skills, CLAUDE.md и память "
                 "отключены, но в контексте модели остаются e-mail вошедшего аккаунта и блок окружения "
                 "(рабочая папка, платформа).")
INTERNAL = ("hit your", "usage credits", "agy-doctor", "AGY_SIGNAL", "PERMISSION_DENIED", "--yolo", "rc=1", "rc=15",
            "e-mail вошедшего", "resets 12:20")


def client_texts(rep):
    """Every client-facing string of a report: caveats, client caveats, sample statement, headline sentences."""
    out = list(rep.get("caveats") or []) + list(rep.get("client_caveats") or [])
    out += list((rep.get("full") or {}).get("sample_statement") or [])
    out += list((rep.get("full") or {}).get("client_caveats_en") or [])
    out += list((rep.get("full") or {}).get("method_notes") or [])
    hv = rep.get("headline_v2") or {}
    out += list(hv.get("sentences") or []) + list(hv.get("sentences_en") or [])
    return out


def rich_metrics(ids_c, ids_g, num_c, num_g, rec_c, rec_g):
    return {
        "overall": {"mention_rate": metric(0.2, num_c + num_g, ids_c + ids_g, ci=(0.13, 0.28))},
        "by_engine": {"claude-cli": {"mention_rate": metric(0.2, num_c, ids_c, ci=(0.10, 0.36))},
                      "gemini": {"mention_rate": metric(0.19, num_g, ids_g, ci=(0.10, 0.34))}},
        "roles": {"source": "facts.json",
                  "by_engine": {"claude-cli": {"recommendation_rate": metric(0.0, rec_c, ids_c, ci=(0.0, 0.05)),
                                               "first_place_rate_judged": metric(0.0, [], ids_c, ci=(0.0, 0.05))},
                                "gemini": {"recommendation_rate": metric(0.1, rec_g, ids_g, ci=(0.03, 0.2)),
                                           "first_place_rate_judged": metric(0.1, rec_g, ids_g, ci=(0.03, 0.2))}}},
        "engine_by_intent": {"cells": {"claude-cli": {"i1": {"mention_rate": metric(0.06, num_c[:1], ids_c[:4])}},
                                       "gemini": {"i1": {"mention_rate": metric(0.47, num_g[:2], ids_g[:4])}}},
                             "differences": [{"intent_id": "i1", "engines": ["claude-cli", "gemini"],
                                              "metric": "mention_rate", "diff": 0.41, "ci95": [-0.03, 0.86],
                                              "mde": 0.45, "verdict": "not_distinguishable", "text": "noise"}]},
        "competitor_instead": {"overall": metric(0.5, ids_c[:3], ids_c, ci=(0.3, 0.7)),
                               "by_engine": {"gemini": metric(0.5, ids_g[:2], ids_g)},
                               "by_competitor": [{"name": "AI Society Vienna", "rate": metric(0.5, ids_g[:2], ids_g)}]},
        "identity": {"declared_lookalikes": ["AI Society Vienna"],
                     "by_engine": {"gemini": {"identity_fusion_rate": metric(0.7, num_g[:1], num_g)}}},
    }


class TestSanitiser(unittest.TestCase):
    def test_real_strings_are_internal(self):
        for s in REAL_ERRORS + [OLD_ISOLATION]:
            self.assertFalse(R.is_client_safe(s), s)
            clean = R.sanitize_client_text(s)
            for w in INTERNAL:
                self.assertNotIn(w, clean)

    def test_safe_text_untouched(self):
        s = "Не получено 7 ответов (claude-cli: 5, gemini: 2); они исключены из всех знаменателей."
        self.assertEqual(R.sanitize_client_text(s), s)
        self.assertTrue(R.is_client_safe(R.ENGINE_CAVEAT))
        self.assertTrue(all(R.is_client_safe(c) for c in R.ISOLATION_CAVEATS.values()))

    def test_error_categories(self):
        self.assertEqual(R.error_category(REAL_ERRORS[0]), "usage_limit")
        self.assertEqual(R.error_category(REAL_ERRORS[1]), "tool_refused")
        self.assertEqual(R.error_category("TimeoutError: slow"), "timeout")
        cav = R._failed_caveat([{"engine": "claude-cli", "error": REAL_ERRORS[0]},
                                {"engine": "gemini", "error": REAL_ERRORS[1]}], requested=10)
        # P2: one neutral sentence with its denominator; the raw category is not in client text
        self.assertIn("Не получено 2 из 10 запрошенных ответов (Claude: 1, Gemini: 1): ответ не получен", cav)
        self.assertNotIn("лимит", cav)
        en = R._failed_caveat([{"engine": "claude-cli", "error": REAL_ERRORS[0]}], "en")
        self.assertTrue(R.is_client_safe(en), en)


class TestHeadlineAndRows(B1Env):
    def _seed(self):
        mid, ids, hits = seed_measurement(self.store, domain="saii.at", engine="claude-cli", with_report=False)
        return mid, ids, hits

    def test_headline_v2_sentences_rows_and_order(self):
        mid, ids, hits = self._seed()
        offer = self.store.read_json(mid, "offer")
        offer["name"] = "SAII"
        self.store.write_json(mid, "offer", offer)
        ids_g = [i.replace("claude-cli", "gemini") for i in ids]
        hits_g = [i.replace("claude-cli", "gemini") for i in hits] or ids_g[:1]
        m = self.store.read_json(mid, "metrics")
        m.update(rich_metrics(ids, ids_g, hits, hits_g, [], hits_g[:1]))
        self.store.write_json(mid, "metrics", m)
        self.store.write_json(mid, "facts", {"version": 1, "answers_labelled": hits, "facts": [
            {"fact_id": "f1", "answer_id": hits[0], "kind": "mention", "offer_id": "offer", "role": "listed",
             "phrase": "x", "validation": {"status": "valid"}}], "per_answer": {}})
        rep = R.build_report(self.store, mid, write=False)
        hv = rep["headline_v2"]
        s = hv["sentences"]
        k, n = len(hits), len(ids)
        self.assertTrue(s[0].startswith(f"Claude называет «SAII» в {k} из {n} ответов на вопросы без бренда ("), s[0])
        self.assertIn("95% ДИ 10-36%", s[0])
        self.assertIn(f"рекомендует в 0 из {n}", s[0])
        self.assertIn("первое место по разметке", s[0])
        self.assertTrue(s[1].startswith("Gemini называет «SAII»"))
        self.assertTrue(any(x.startswith("Конкурент назван вместо «SAII»") for x in s))
        self.assertTrue(any(x.startswith("Слияние с AI Society Vienna") for x in s))
        self.assertTrue(any("не различимо, наименьшая различимая разница 45 п.п." in x for x in s))
        self.assertFalse(any("noise" in x or "шум" in x for x in s))
        self.assertTrue(s[-1].startswith("Все движки вместе"))  # pooled after the breakdown
        self.assertFalse(any("GeoHealth" in x for x in s))
        self.assertEqual(hv["inputs"]["roles"], "metrics.roles")
        # rows
        rows = rep["full"]["rows"]
        need = {"row_id", "label", "engine", "collector", "numerator_ids", "denominator_ids", "value", "ci95",
                "verdict", "calc", "fact_ids"}
        self.assertTrue(rows)
        for r in rows:
            self.assertTrue(need <= set(r), r)
            self.assertTrue(r["calc"].startswith("k/n"))
        ids_by = {r["row_id"]: r for r in rows}
        self.assertEqual(ids_by["mention_rate.claude-cli"]["denominator_ids"], ids)
        self.assertEqual(ids_by["mention_rate.claude-cli"]["collector"], "fixture")  # seeded from mock answers
        self.assertEqual(ids_by["mention_rate.claude-cli"]["fact_ids"], ["f1"])
        for rid in ("recommendation_rate.gemini", "first_place_judged.gemini", "competitor_instead.gemini",
                    "identity_fusion.gemini", "mention_rate.all"):
            self.assertIn(rid, ids_by)
        # order: results, then method, then caveats
        keys = list(rep)
        self.assertLess(keys.index("headline_v2"), keys.index("sample"))
        self.assertLess(keys.index("top_gaps"), keys.index("caveats"))
        self.assertLess(keys.index("sample"), keys.index("caveats"))
        text = R.render_headline_text(rep)
        self.assertIn("Claude называет «SAII»", text)
        self.assertIn("движок", text)

    def test_without_roles_says_only_what_is_measured(self):
        mid, ids, hits = self._seed()
        rep = R.build_report(self.store, mid, write=False)
        s = rep["headline_v2"]["sentences"]
        self.assertNotIn("рекомендует", s[0])
        self.assertTrue(any("ещё не размечены" in x for x in s))
        self.assertIsNone(rep["headline_v2"]["inputs"]["roles"])
        self.assertTrue(any("Доля рекомендаций ещё не размечена" in c for c in rep["client_caveats"]))

    def test_facts_fallback_counts(self):
        mid, ids, hits = self._seed()
        pa = {h: {"offer": {"mentioned": True, "role": "recommended", "recommended": True, "place": 1,
                            "fact_ids": ["f9"], "valid": True}} for h in hits[:1]}
        self.store.write_json(mid, "facts", {"version": 1, "answers_labelled": hits, "facts": [], "per_answer": pa})
        rep = R.build_report(self.store, mid, write=False)
        hv = rep["headline_v2"]
        self.assertEqual(hv["inputs"]["roles"], "facts.json")
        self.assertIn(f"рекомендует в {len(pa)} из {len(ids)}", hv["sentences"][0])
        self.assertIn("интервал не посчитан", hv["sentences"][0])
        self.assertEqual(rep["full"]["facts_summary"]["labelled"], len(hits))

    def test_missing_files_never_raise(self):
        mid = self.store.new_measurement("empty.example")
        rep = R.build_report(self.store, mid, write=False)
        self.assertEqual(rep["headline_v2"]["sentences"], ["Метрики видимости ещё не посчитаны."])
        self.assertEqual(rep["full"]["rows"], [])
        self.assertIsNone(rep["full"]["facts_summary"])
        self.assertIsNone(rep["full"]["review_queue"])
        self.assertEqual(rep["full"]["approval"]["status"], "no_plan_version")
        self.assertNotIn("d4b_errors", rep["full"])
        self.assertIsInstance(R.render_headline_text(rep), str)
        self.assertIsInstance(R.render_headline_text({}), str)
        self.assertIsInstance(R.render_headline_text({"headline_v2": "garbage"}), str)

    def test_funnel_statuses_gates_and_queue(self):
        mid, ids, hits = self._seed()
        a = self.store.read_answer(mid, ids[0])
        self.store.save_answer(mid, {**a, "answer_id": "a-claude-cli-x-r1", "status": "no_ai_block", "ok": False})
        self.store.save_answer(mid, {**a, "answer_id": "a-claude-cli-x-r2", "ok": False, "status": "collection_error",
                                     "error": REAL_ERRORS[0]})
        self.store.write_json(mid, "plan_version", {"plan_id": "p", "version": 1, "content_hash": "abc",
                                                    "expected": {"calls_total": 20}})
        self.store.write_json(mid, "approvals", [{"content_hash": "abc", "approved_by": "ci", "approved_at": "t",
                                                  "mode": "auto:test"}])
        self.store.write_json(mid, "confirmation", {"confirmed_by": "ci", "mode": "auto:test", "items": {}})
        self.store.write_json(mid, "review_queue", [{"fact_id": "f1", "answer_id": ids[0], "reasons": ["x"],
                                                     "status": "open"}])
        self.store.write_json(mid, "alternatives", {"version": 1, "alternatives": []})
        rep = R.build_report(self.store, mid, write=False)
        f = rep["full"]["funnel"]["overall"]
        self.assertTrue(rep["full"]["funnel"]["source"].startswith("report"))
        self.assertEqual(f["planned"], 20)
        self.assertEqual(f["no_ai_block"], 1)
        self.assertEqual(f["collection_error"], 1)
        self.assertEqual(f["received"], len(ids))
        self.assertEqual(f["open_review_items"], 1)
        ap = rep["full"]["approval"]
        self.assertEqual(ap["status"], "approved")
        self.assertIn("подтверждено автоматически (тест)", ap["label"])
        self.assertIn("подтверждено автоматически (тест)", ap["confirmation"]["label"])
        self.assertEqual(rep["full"]["review_queue"]["open"], 1)
        self.assertEqual(rep["full"]["alternatives"], {"version": 1, "alternatives": []})
        self.assertIn("подтверждено автоматически (тест)", R.render_headline_text(rep))
        # S-B2 (E2 13.12): the raw engine string goes to operator_log.jsonl only; failed_answers carry the category
        self.assertTrue(all(x["error"] == R.NEUTRAL_FAIL_RU for x in rep["full"]["failed_answers"]))  # P2: neutral
        self.assertNotIn("hit your", json.dumps(rep, ensure_ascii=False))
        self.assertTrue(any("hit your" in (r.get("error_raw") or "") for r in self.store.read_operator_log(mid)))
        for t in client_texts(rep):
            self.assertTrue(R.is_client_safe(t), t)
        # person and lead-demo modes
        self.assertIn("подтверждено: Artem", R.approval_block({"content_hash": "h"}, [
            {"content_hash": "h", "approved_by": "Artem", "approved_at": "t", "mode": "person"}], None)["label"])
        self.assertIn("лидом для демо", R.approval_block({"content_hash": "h"}, [
            {"content_hash": "h", "approved_by": "lead", "mode": "lead-demo"}], None)["label"])
        self.assertEqual(R.approval_block({"content_hash": "h"}, [], None)["status"], "not_approved")

    def test_client_caveats_limit_and_summary(self):
        mid, ids, hits = self._seed()
        m = self.store.read_json(mid, "metrics")
        m["competitors"] = [{"name": f"C{i}", "mention_rate": metric(0.1, [], ids), "top3_rate": metric(0.1, [], ids)}
                            for i in range(25)]
        self.store.write_json(mid, "metrics", m)
        plan = self.store.read_json(mid, "plan")
        plan["engines"] = ["claude-cli", "gemini"]
        plan["engines_stopped"] = {"claude-cli": REAL_ERRORS[2]}
        self.store.write_json(mid, "plan", plan)
        rep = R.build_report(self.store, mid, write=False)
        self.assertLessEqual(len(rep["client_caveats"]), 5)
        self.assertTrue(rep["full"]["method_notes"])
        s = R.summary(rep, "en")
        self.assertLessEqual(len(s["competitors"]), 10)
        self.assertLessEqual(len(s["caveats"]), 5)
        self.assertEqual(s["language"], "en")
        self.assertTrue(all(R.is_client_safe(c) for c in s["caveats"]))
        self.assertTrue(s["caveats"][0].startswith("Answers come from models"))
        self.assertTrue(s["headline_v2"]["sentences"][0].startswith("Claude names"))
        self.assertNotIn("full", s)
        ru = R.summary(rep, "ru")
        self.assertTrue(ru["caveats"][0].startswith("Ответы получены"))
        for t in client_texts(rep):
            self.assertTrue(R.is_client_safe(t), t)


class TestClaimChecks(B1Env):
    def test_fixture_claims(self):
        fx = json.loads((FIX / "claims_fixture.json").read_text(encoding="utf-8"))
        checks = R.claim_checks(None, None, fx["claims"], answers=fx["answers"], parsed=fx["parsed"])
        got = {c["item_id"]: c for c in checks}
        for item_id, verdict in fx["expected"].items():
            self.assertEqual(got[item_id]["verdict"], verdict, (item_id, got[item_id]))
        self.assertEqual(got["it_0000000a"]["mentions"], 2)
        self.assertEqual(got["it_0000000a"]["runs"], 3)
        self.assertEqual(got["it_0000000a"]["evidence_urls"], ["https://club.example/about"])
        for c in checks:
            self.assertTrue({"item_id", "verdict", "mentions", "runs", "evidence_urls"} <= set(c))

    def test_no_offer_answers_not_measured(self):
        checks = R.claim_checks(None, None, [{"item_id": "it_00000001", "text": "A long enough claim text here",
                                              "status": "confirmed"}], answers=[], parsed={})
        self.assertEqual(checks[0]["verdict"], "not_measured")


@unittest.skipUnless((PROJECT / "data" / "measurements" / SAII).exists(), "SAII measurement not on disk")
class TestRealSaii(unittest.TestCase):
    """Read-only, in memory (write=False): the saved folder is not touched."""

    @classmethod
    def setUpClass(cls):
        cls.store = Store(PROJECT / "data")
        cls.rep = R.build_report(cls.store, SAII, write=False)

    def test_headline_and_clean_client_text(self):
        s = self.rep["headline_v2"]["sentences"]
        # interval left open: D2 recomputes it (clusters) while this round runs
        self.assertTrue(s[0].startswith("Claude называет «SAII» в 13 из 65 ответов на вопросы без бренда (20%, 95% ДИ "), s[0])
        self.assertTrue(s[1].startswith("Gemini называет «SAII» в 14 из 71"))
        self.assertTrue(any(x.startswith("Все движки вместе") and "27 из 136" in x for x in s))
        for t in client_texts(self.rep):
            self.assertTrue(R.is_client_safe(t), t)
        self.assertLessEqual(len(self.rep["client_caveats"]), 5)
        self.assertEqual(self.rep["full"]["funnel"]["overall"]["collection_error"], 7)
        # S-B2: stored raw errors are read through store.public_view: category + reader sentence only
        self.assertTrue(all(x["error"] == R.NEUTRAL_FAIL_RU and x["category"] == "not_received"  # P2: neutral
                            for x in self.rep["full"]["failed_answers"]))
        self.assertNotIn("You've hit your", json.dumps(self.rep["full"]["failed_answers"], ensure_ascii=False))
        self.assertEqual(self.rep["full"]["approval"]["status"], "no_plan_version")

    def test_rows_lead_to_answers(self):
        rows = {r["row_id"]: r for r in self.rep["full"]["rows"]}
        r = rows["mention_rate.claude-cli"]
        self.assertEqual((len(r["numerator_ids"]), len(r["denominator_ids"])), (13, 65))
        for aid in r["numerator_ids"]:
            self.assertIsNotNone(self.store.read_answer(SAII, aid))

    def test_two_example_claims(self):
        checks = R.claim_checks(self.store, SAII, [
            {"item_id": "it_0000000a", "text": "SAII is a student AI club at WU Vienna", "status": "confirmed"},
            {"item_id": "it_0000000b", "text": "SAII runs paid AI workshops for companies with a GDPR focus",
             "status": "not_confirmed"}])
        self.assertEqual(checks[0]["verdict"], "seen")
        self.assertGreater(checks[0]["mentions"], 0)
        self.assertTrue(checks[0]["evidence_urls"])
        self.assertEqual(checks[1]["verdict"], "not_seen")


if __name__ == "__main__":
    unittest.main()
