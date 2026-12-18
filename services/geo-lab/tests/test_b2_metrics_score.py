import json
import os
import random
import unittest

os.environ.setdefault("GEOLAB_NO_LIVE", "1")

from geolab import entities, judge, metrics, parser, score, stats  # noqa: E402

OFFER = {"name": "SAII", "aliases": ["SAII"], "domain": "saii.at", "url": "https://saii.at",
         "claims": [{"id": "c1", "kind": "event", "text": "Hack Night 15 January 2027", "value": "2027-01-15"}]}
JOBS = {"jobs": [], "intents": [{"id": "i1", "weight": 0.5, "weight_source": "equal"},
                                {"id": "i2", "weight": 0.5, "weight_source": "equal"}]}
ENGINES = ["claude-cli", "gemini"]


def build(p_offer, seed=0, reps=3, n_prompts=6, p_engine=None):
    """Synthetic measurement: deterministic answers where the offer appears with p_offer[prompt]."""
    rng = random.Random(seed)
    prompts = [{"id": "p%02d" % i, "intent_id": "i1" if i <= n_prompts // 2 else "i2", "family": "non_branded",
                "language": "en" if i % 2 else "de", "text": "q"} for i in range(1, n_prompts + 1)]
    prompts += [{"id": "c01", "intent_id": "i1", "family": "comparison", "language": "en", "competitor": "SAIC"},
                {"id": "b01", "intent_id": "i1", "family": "brand_probe", "language": "en"}]
    answers = []
    for p in prompts:
        for e in ENGINES:
            for r in range(1, reps + 1):
                aid = "a-%s-%s-r%d" % (e, p["id"], r)
                if p["family"] == "non_branded":
                    lst = ["AI Society Vienna Tech", "SAIC", "Data Club"]
                    pv = p_engine[e] if p_engine else p_offer[p["id"]]
                    if rng.random() < pv:
                        lst.insert(rng.randrange(4), "SAII")
                    text = "\n".join("%d. **%s** – nice" % (k + 1, n) for k, n in enumerate(lst))
                    text += "\n\nSources:\n- https://guide.example/x\n- https://saii.at/a" if rng.random() < 0.5 else ""
                elif p["family"] == "comparison":
                    text = "SAII vs SAIC: SAII is better for beginners."
                else:
                    text = "SAII is a student club. Its next Hack Night will take place on 14 March 2026."
                answers.append({"answer_id": aid, "prompt_id": p["id"], "engine": e, "rep": r, "ok": True,
                                "raw_text": text, "ts": "2026-12-12T12:00:00+00:00", "citations": []})
    answers.append({"answer_id": "a-failed", "prompt_id": "p01", "engine": "gemini", "rep": 9, "ok": False,
                    "raw_text": "", "error": "timeout"})
    return answers, prompts


def fake_llm(purpose, prompt, schema_hint=""):
    ids = [l.split("answer_id: ")[1].split(" ")[0] for l in prompt.split("\n") if l.startswith("=== answer_id")]
    res = []
    for i in ids:
        r = {"answer_id": i, "sentiment": 0.5, "facts": [], "comparison": None}
        if "-c01-" in i:
            r["comparison"] = {"winner": "offer" if i.endswith("r1") else "tie", "competitor": "SAIC"}
        if "-b01-" in i:
            r["facts"] = [{"text": "Hack Night on 14 March 2026", "kind": "date", "status": "stale", "claim_id": "c1"},
                          {"text": "student club", "kind": "feature", "status": "matches", "claim_id": None}]
        res.append(r)
    return {"results": res}


def pipeline(p_offer, seed=0, llm=None, **kw):
    """kw: reps, n_prompts, p_engine (passed to build)."""
    answers, prompts = build(p_offer, seed, **kw)
    parsed = [parser.parse_answer(a, OFFER) for a in answers if a["ok"]]
    ents = entities.build_entities(parsed, OFFER)
    parsed = entities.apply(parsed, ents, OFFER)
    parsed = judge.judge_answers(answers, parsed, OFFER, prompts, llm=llm)
    return {"answers": answers, "parsed_list": parsed, "prompts": prompts, "jobs": JOBS, "offer": OFFER,
            "entities": ents}


P_HALF = {"p01": 1.0, "p02": 0.0, "p03": 0.5, "p04": 0.9, "p05": 0.1, "p06": 0.5}


class TestComputeMetrics(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.mi = pipeline(P_HALF, llm=fake_llm)
        cls.m = metrics.compute_metrics(cls.mi["answers"], cls.mi["parsed_list"], cls.mi["prompts"], JOBS, OFFER,
                                        cls.mi["entities"])

    def test_shape(self):
        m = self.m
        self.assertEqual(m["scope"], "non_branded")
        for k in metrics.METRIC_KEYS:
            self.assertIn(k, m["overall"])
            for f in ("value", "n", "k", "ci95", "ci_method", "ci95_runs", "num_ids", "den_ids", "note"):
                self.assertIn(f, m["overall"][k])
        self.assertEqual(set(m["by_engine"]), set(ENGINES))
        self.assertEqual(set(m["by_intent"]), {"i1", "i2"})
        self.assertEqual(set(m["by_language"]), {"en", "de"})
        self.assertIn("c01", m["by_prompt"])
        self.assertEqual(len(m["precision_table"]), 11 * 6)
        self.assertEqual(max(r["prompts"] for r in m["precision_table"]), 60)
        self.assertEqual(m["n_failed_excluded"], 1)
        json.dumps(m)  # serialisable

    def test_traceability(self):
        mr = self.m["overall"]["mention_rate"]
        self.assertEqual(mr["n"], 36)
        self.assertEqual(len(mr["den_ids"]), 36)
        self.assertEqual(mr["k"], len(mr["num_ids"]))
        self.assertTrue(set(mr["num_ids"]) <= set(mr["den_ids"]))
        pmap = {p["answer_id"]: p for p in self.mi["parsed_list"]}
        self.assertTrue(all(pmap[i]["offer_mentioned"] for i in mr["num_ids"]))
        self.assertFalse(any(pmap[i]["offer_mentioned"] for i in set(mr["den_ids"]) - set(mr["num_ids"])))
        self.assertNotIn("a-failed", mr["den_ids"])
        self.assertTrue(all("-p" in i for i in mr["den_ids"]))  # non_branded only

    def test_macro_value_matches_by_prompt(self):
        bp = self.m["by_prompt"]
        rates = [bp[p][e]["mentions"] / bp[p][e]["n"] for p in P_HALF for e in ENGINES]
        self.assertAlmostEqual(self.m["overall"]["mention_rate"]["value"], sum(rates) / len(rates), places=4)
        lo, hi = self.m["overall"]["mention_rate"]["ci95"]
        self.assertTrue(lo <= self.m["overall"]["mention_rate"]["value"] <= hi)

    def test_competitors_comparison_accuracy_sources(self):
        names = [c["name"] for c in self.m["competitors"]]
        self.assertIn("SAIC", names)
        saic = [c for c in self.m["competitors"] if c["name"] == "SAIC"][0]
        self.assertEqual(saic["mention_rate"]["value"], 1.0)
        self.assertEqual(saic["type"], "direct")
        wr = self.m["comparison"]["win_rate"]
        self.assertAlmostEqual(wr["value"], 0.6667)  # r1 wins, r2/r3 ties -> (1 + .5 + .5) / 3
        self.assertEqual(self.m["accuracy"]["facts_checked"], 12)  # 6 probe answers x 2 facts, rule date deduped
        self.assertEqual(self.m["accuracy"]["error_rate"]["value"], 0.5)
        doms = {s["domain"]: s for s in self.m["sources"]}
        self.assertTrue(doms["saii.at"]["mentions_offer"])
        self.assertEqual(self.m["overall"]["sentiment"]["value"], 0.5)

    def test_rules_mode_sentiment_note(self):
        mi = pipeline(P_HALF)
        m = metrics.compute_metrics(mi["answers"], mi["parsed_list"], mi["prompts"], JOBS, OFFER, mi["entities"])
        self.assertIsNone(m["overall"]["sentiment"]["value"])
        self.assertIn("not judged", m["overall"]["sentiment"]["note"])
        self.assertIsNone(m["comparison"]["win_rate"]["value"])
        self.assertEqual(m["accuracy"]["stale"], 6)  # date rule: one stale fact in each of 6 brand_probe answers

    def test_keyword_weights(self):
        jobs = {"intents": [{"id": "i1", "weight": 0.9, "weight_source": "keywords"},
                            {"id": "i2", "weight": 0.1, "weight_source": "keywords"}]}
        p = {"p01": 1.0, "p02": 1.0, "p03": 1.0, "p04": 0.0, "p05": 0.0, "p06": 0.0}
        mi = pipeline(p)
        m = metrics.compute_metrics(mi["answers"], mi["parsed_list"], mi["prompts"], jobs, OFFER, mi["entities"])
        self.assertAlmostEqual(m["overall"]["mention_rate"]["value"], 0.9, places=4)
        self.assertIn("keywords", m["weighting"])

    def test_empty(self):
        m = metrics.compute_metrics([], [], [], {}, OFFER, {"entities": []})
        self.assertIsNone(m["overall"]["mention_rate"]["value"])
        json.dumps(m)


class TestCompare(unittest.TestCase):
    def test_improved_and_no_change(self):
        a = pipeline({k: 0.0 for k in P_HALF}, seed=1, reps=4)
        b = pipeline({k: 0.9 for k in P_HALF}, seed=2, reps=4)
        r = metrics.compare(a, b)
        self.assertEqual(r["verdict"], "signal")
        self.assertEqual(r["verdict_legacy"], "improved")
        self.assertGreater(r["diff"], 0.5)
        self.assertEqual(r["n_pairs"], 12)
        self.assertIsNotNone(r["mde"])
        self.assertAlmostEqual(r["control"]["baseline"], r["control"]["followup"], places=6)
        self.assertFalse(r["control"]["drift_warning"])
        same = metrics.compare(a, pipeline({k: 0.0 for k in P_HALF}, seed=3, reps=4))
        self.assertEqual(same["verdict"], "noise")
        self.assertEqual(same["verdict_legacy"], "no detectable change")
        json.dumps(r)

    def test_scope_engines(self):
        a = pipeline(P_HALF, seed=1)
        r = metrics.compare(a, a, scope={"family": "non_branded", "engines": ["gemini"]})
        self.assertEqual(r["n_pairs"], 6)
        self.assertEqual(r["diff"], 0.0)

    def test_unsupported_metric(self):
        with self.assertRaises(ValueError):
            metrics.compare({}, {}, metric="sentiment")


class TestGeoHealth(unittest.TestCase):
    def test_full_and_renormalised(self):
        mi = pipeline(P_HALF, llm=fake_llm)
        m = metrics.compute_metrics(mi["answers"], mi["parsed_list"], mi["prompts"], JOBS, OFFER, mi["entities"])
        g = score.geohealth(m, {"score": 0.6})
        self.assertEqual(g["version"], "v0")
        # D2 13.12: parts with verdict not_enough_data are excluded (here comparison and accuracy: few answers)
        ex = {p["id"] for p in g["excluded_parts"]}
        self.assertEqual(g["weights_renormalised"], bool(ex))
        for pid, ref in (("comparison", m["comparison"]["win_rate"]), ("accuracy", m["accuracy"]["error_rate"])):
            self.assertEqual(pid in ex, ref.get("verdict") == "not_enough_data" or ref.get("value") is None)
        self.assertAlmostEqual(sum(p["weight"] for p in g["parts"]), 1.0, places=3)
        self.assertTrue(g["ci95"][0] <= g["score"] <= g["ci95"][1])
        self.assertEqual(g["ci_method"], "bootstrap_prompts+parametric")
        vis = m["overall"]["mention_rate"]["value"]
        nominal = {"visibility": (0.35, vis), "prominence": (0.20, m["overall"]["top3_rate"]["value"]),
                   "comparison": (0.10, 2 / 3), "accuracy": (0.15, 0.5), "sentiment": (0.05, 0.75),
                   "technical": (0.15, 0.6)}
        use = {k: v for k, v in nominal.items() if k not in ex}
        tot = sum(w for w, _ in use.values())
        exp = 100 * sum(w / tot * v for w, v in use.values())
        self.assertAlmostEqual(g["score"], exp, delta=0.06)
        g2 = score.geohealth(m, None)
        self.assertTrue(g2["weights_renormalised"])
        tech = [p for p in g2["parts"] if p["id"] == "technical"][0]
        self.assertIsNone(tech["value"])
        self.assertIn("нет данных", tech["note"])
        self.assertAlmostEqual(sum(p["weight"] for p in g2["parts"]), 1.0, places=3)
        self.assertEqual(score.geohealth(m, {"score": 0.6}), g)  # deterministic

    def test_nothing_available(self):
        g = score.geohealth({}, None)
        self.assertIsNone(g["score"])


if __name__ == "__main__":
    unittest.main()
