import datetime as dt
import json
import os
import unittest

os.environ.setdefault("GEOLAB_NO_LIVE", "1")

from geolab import entities, judge, parser  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))


def read_json(path):
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


OFFERS = read_json(os.path.join(HERE, "fixtures", "b2", "offers.json"))
SAII = OFFERS["saii"]


def ans(aid, text, pid="p01", ts="2026-12-12T12:00:00+01:00", engine="mock"):
    return {"answer_id": aid, "prompt_id": pid, "engine": engine, "ts": ts, "ok": True, "raw_text": text, "rep": 1}


class TestEntities(unittest.TestCase):
    def setUp(self):
        texts = [
            "1. **FitInn** – cheap\n2. **John Harris Fitness GmbH** – premium\n3. **SAII** – club",
            "1. **Fit Inn Wien** – cheap\n2. **SAIC** – collective\n3. **John Harris Fitness** – pool",
            "Popular are AI Society Vienna Tech, SAIC and FitInn. Also John Harris Fitness is nice.",
        ]
        self.answers = [ans("a%d" % i, t) for i, t in enumerate(texts)]
        self.parsed = [parser.parse_answer(a, SAII) for a in self.answers]

    def test_rules_merge_and_offer(self):
        E = entities.build_entities(self.parsed, SAII)
        names = {e["name"]: e for e in E["entities"]}
        self.assertEqual(E["built_by"], "rules")
        self.assertEqual(E["entities"][0]["type"], "offer")
        self.assertIn("SAII", E["entities"][0]["aliases"])
        fit = [e for e in E["entities"] if "FitInn" in e["aliases"]]
        self.assertEqual(len(fit), 1)
        self.assertIn("Fit Inn Wien", fit[0]["aliases"])
        jh = [e for e in E["entities"] if "John Harris Fitness" in e["aliases"]]
        self.assertEqual(len(jh), 1)
        self.assertIn("John Harris Fitness GmbH", jh[0]["aliases"])
        self.assertIn("SAIC", names)
        self.assertNotEqual(names["SAIC"]["type"], "offer")
        self.assertEqual(names["SAIC"]["type"], "direct")
        self.assertEqual(names["SAIC"]["type_source"], "rules")
        self.assertEqual(len({e["id"] for e in E["entities"]}), len(E["entities"]))

    def test_offer_entity_exists_when_not_mentioned(self):
        E = entities.build_entities([], SAII)
        self.assertEqual(E["entities"][0]["type"], "offer")

    def test_hints(self):
        E = entities.build_entities(self.parsed, SAII, hints={"SAIC": "indirect"})
        saic = [e for e in E["entities"] if e["name"] == "SAIC"][0]
        self.assertEqual((saic["type"], saic["type_source"]), ("indirect", "hint"))

    def test_apply_sets_ids_and_promotes_known_names(self):
        E = entities.build_entities(self.parsed, SAII)
        out = entities.apply(self.parsed, E, SAII)
        jh = [e for e in E["entities"] if "John Harris Fitness" in e["aliases"]][0]
        third = out[2]
        self.assertIn(jh["id"], [b["entity_id"] for b in third["brands"]])
        promoted = [b for b in third["brands"] if b["entity_id"] == jh["id"]][0]
        self.assertEqual(promoted["source"], "known_entity")
        self.assertEqual([b["position"] for b in third["brands"]], list(range(1, len(third["brands"]) + 1)))
        self.assertTrue(all(b["entity_id"] for b in out[0]["brands"]))
        self.assertTrue(out[0]["offer_mentioned"])
        self.assertEqual(self.parsed[2]["n_brands"] + 1, third["n_brands"])  # input not mutated

    def _llm_valid(self, purpose, prompt, schema_hint=""):
        E = self._E
        by = {e["name"]: e["id"] for e in E["entities"]}
        fit = [e["id"] for e in E["entities"] if "FitInn" in e["aliases"]][0]
        return {"entities": [{"id": by["SAIC"], "keep": True, "type": "indirect", "merge_into": None},
                             {"id": by["AI Society Vienna Tech"], "keep": False, "type": "other", "merge_into": None},
                             {"id": fit, "keep": True, "type": "direct", "merge_into": None}]}

    def test_llm_valid(self):
        self._E = entities.build_entities(self.parsed, SAII)
        E = entities.build_entities(self.parsed, SAII, llm=self._llm_valid)
        self.assertEqual(E["built_by"], "llm")
        names = {e["name"]: e for e in E["entities"]}
        self.assertEqual(names["SAIC"]["type"], "indirect")
        self.assertEqual(names["SAIC"]["type_source"], "llm")
        self.assertNotIn("AI Society Vienna Tech", names)
        self.assertEqual(E["dropped"][0]["name"], "AI Society Vienna Tech")
        out = entities.apply(self.parsed, E, SAII)
        self.assertNotIn("AI Society Vienna Tech", [b["name_raw"] for b in out[2]["brands"]])

    def test_llm_merge(self):
        base = entities.build_entities(self.parsed, SAII)
        saic = [e["id"] for e in base["entities"] if e["name"] == "SAIC"][0]
        aisv = [e["id"] for e in base["entities"] if e["name"] == "AI Society Vienna Tech"][0]
        E = entities.build_entities(self.parsed, SAII, llm=lambda *a, **k: {"entities": [
            {"id": aisv, "keep": True, "type": "direct", "merge_into": saic}]})
        saic_e = [e for e in E["entities"] if e["name"] == "SAIC"][0]
        self.assertIn("AI Society Vienna Tech", saic_e["aliases"])
        self.assertEqual(E["merged"][0]["into"], saic)

    def test_llm_malformed_and_exception_fall_back(self):
        rules = entities.build_entities(self.parsed, SAII)
        for bad in ["not json", {"entities": "x"}, {"entities": [{"id": "e999", "keep": "yes"}]}, [1, 2]]:
            with self.subTest(bad=bad):
                E = entities.build_entities(self.parsed, SAII, llm=lambda *a, **k: bad)
                self.assertEqual(E["built_by"], "rules")
                self.assertEqual([e["name"] for e in E["entities"]], [e["name"] for e in rules["entities"]])
                self.assertIn("rules kept", E["note"])

        def boom(*a, **k):
            raise RuntimeError("cap reached")
        E = entities.build_entities(self.parsed, SAII, llm=boom)
        self.assertEqual(E["built_by"], "rules")
        self.assertIn("cap reached", E["note"])

    def test_canon(self):
        self.assertEqual(entities.canon("The Impact Hub Vienna GmbH"), "impact hub")
        self.assertEqual(entities.canon("Müller Coworking Wien"), "muller coworking")
        self.assertNotEqual(entities.canon("SAII"), entities.canon("SAIC"))


class TestJudgeRules(unittest.TestCase):
    prompts = [{"id": "p01", "family": "non_branded"}, {"id": "c1", "family": "comparison", "competitor": "SAIC"},
               {"id": "b1", "family": "brand_probe"}]

    def _run(self, texts, llm=None, pids=None, **kw):
        answers = [ans("a%d" % i, t, pid=(pids[i] if pids else "p01")) for i, t in enumerate(texts)]
        parsed = [parser.parse_answer(a, SAII) for a in answers]
        return judge.judge_answers(answers, parsed, SAII, self.prompts, llm=llm, **kw), parsed

    def test_stale_date(self):
        out, _ = self._run(["**SAII** runs hack nights. Its next event, the AI Hack Night, will take place on 14 March 2026."])
        f = out[0]["offer_facts"]
        self.assertEqual(len(f), 1)
        self.assertEqual(f[0]["status"], "stale")
        self.assertEqual(out[0]["judged_by"], "rules")
        self.assertIsNone(out[0]["sentiment"])

    def test_past_and_future_and_claim_match(self):
        out, _ = self._run([
            "SAII held a hackathon that took place on 3 May 2026.",
            "SAII: the next AI Hack Night will take place on 15 January 2027.",
            "SAII nächste Veranstaltung findet am 20.02.2027 statt.",
            "Следующий хакатон SAII состоится 1 марта 2026 года.",
        ])
        self.assertEqual(out[0]["offer_facts"], [])
        self.assertEqual([x["status"] for x in out[1]["offer_facts"]], ["matches"])
        self.assertEqual(out[1]["offer_facts"][0]["claim_id"], "c1")
        self.assertEqual(out[2]["offer_facts"], [])
        self.assertEqual([x["status"] for x in out[3]["offer_facts"]], ["stale"])

    def test_dates_only_near_offer_unless_brand_probe(self):
        t = "AI Society Vienna Tech: next meetup will take place on 1 March 2026."
        out, _ = self._run([t, t], pids=["p01", "b1"])
        self.assertEqual(out[0]["offer_facts"], [])
        self.assertEqual(out[1]["offer_facts"][0]["status"], "stale")

    def test_find_dates_formats(self):
        got = [d for d, _, _ in judge.find_dates("2026-03-14, 14.03.2026, March 14, 2026, 14 März 2026, 14 марта 2026")]
        self.assertEqual(got, [dt.date(2026, 3, 14)] * 5)


class TestJudgeLLM(unittest.TestCase):
    prompts = TestJudgeRules.prompts

    def setUp(self):
        self.calls = []
        texts = ["I would not recommend SAII for researchers. Membership costs 50 EUR.",
                 "SAII vs SAIC: SAII wins for beginners.",
                 "SAIC and AI Society Vienna Tech are popular."]
        self.answers = [ans("a0", texts[0]), ans("a1", texts[1], pid="c1"), ans("a2", texts[2])]
        self.parsed = [parser.parse_answer(a, SAII) for a in self.answers]

    def good(self, purpose, prompt, schema_hint=""):
        self.calls.append(prompt)
        return {"results": [
            {"answer_id": "a0", "sentiment": -0.7, "facts": [
                {"text": "Membership costs 50 EUR", "kind": "price", "status": "contradicts", "claim_id": "c2", "note": ""},
                {"text": "The founder of SAII is Jane Doe", "kind": "person", "status": "unknown", "claim_id": None},
                {"text": "SAII's president studies at TU Wien", "kind": "other", "status": "unknown", "claim_id": None}],
             "comparison": {"winner": "offer", "competitor": "x"}},
            {"answer_id": "a1", "sentiment": 0.6, "facts": [], "comparison": {"winner": "offer", "competitor": "SAIC"}}]}

    def test_valid(self):
        out = judge.judge_answers(self.answers, self.parsed, SAII, self.prompts, llm=self.good)
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(out[0]["judged_by"], "llm")
        self.assertEqual(out[0]["sentiment"], -0.7)
        self.assertEqual(out[0]["sentiment_label"], "negative")
        self.assertEqual([f["status"] for f in out[0]["offer_facts"]], ["contradicts"])  # person facts dropped
        self.assertIsNone(out[0]["comparison"])  # not a comparison prompt
        self.assertEqual(out[1]["comparison"]["winner"], "offer")
        self.assertEqual(out[2]["judged_by"], "rules")  # offer not named: not sent
        self.assertNotIn("a2", self.calls[0])

    def test_malformed_twice_left_unjudged(self):
        def bad(purpose, prompt, schema_hint=""):
            self.calls.append(1)
            return {"results": [{"answer_id": "a0", "sentiment": 3}]}
        out = judge.judge_answers(self.answers, self.parsed, SAII, self.prompts, llm=bad)
        self.assertEqual(len(self.calls), 2)
        self.assertEqual(out[0]["judged_by"], "rules")
        self.assertIn("failed twice", out[0]["judge_note"])

    def test_retry_succeeds(self):
        seq = [{"oops": 1}]

        def flaky(purpose, prompt, schema_hint=""):
            if seq:
                return seq.pop()
            return self.good(purpose, prompt, schema_hint)
        out = judge.judge_answers(self.answers, self.parsed, SAII, self.prompts, llm=flaky)
        self.assertEqual(out[0]["judged_by"], "llm")

    def test_batches_at_most_12(self):
        answers = [ans("x%d" % i, "SAII is fine number %d." % i) for i in range(25)]
        parsed = [parser.parse_answer(a, SAII) for a in answers]
        sizes = []

        def count(purpose, prompt, schema_hint=""):
            ids = [l.split("answer_id: ")[1].split(" ")[0] for l in prompt.split("\n") if l.startswith("=== answer_id")]
            sizes.append(len(ids))
            return {"results": [{"answer_id": i, "sentiment": 0.1, "facts": [], "comparison": None} for i in ids]}
        out = judge.judge_answers(answers, parsed, SAII, self.prompts, llm=count)
        self.assertEqual(sizes, [12, 12, 1])
        self.assertTrue(all(p["judged_by"] == "llm" for p in out))

    def test_validate_rejects_unknown_ids_and_statuses(self):
        ok, errs = judge.validate_batch({"results": [{"answer_id": "zz"}]}, {"a0"}, set())
        self.assertEqual(ok, {})
        ok, errs = judge.validate_batch({"results": [{"answer_id": "a0", "facts": [{"text": "t", "status": "true"}]}]},
                                        {"a0"}, set())
        self.assertEqual(ok, {})
        ok, errs = judge.validate_batch({"results": [{"answer_id": "a0", "sentiment": None, "facts": [
            {"text": "t", "status": "matches", "claim_id": "c9"}]}]}, {"a0"}, {"c1"})
        self.assertIsNone(ok["a0"]["facts"][0]["claim_id"])
        self.assertTrue(errs)


if __name__ == "__main__":
    unittest.main()
