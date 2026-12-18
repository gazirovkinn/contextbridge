"""Declared look-alikes and identity fusion (round 2 addendum, points a-d)."""
import copy
import json
import os
import unittest

from geolab import entities as ENT
from geolab import metrics as MET
from geolab import parser as P

HERE = os.path.dirname(os.path.abspath(__file__))
FIX = os.path.join(HERE, "fixtures", "b2", "identity", "identity_cases.json")


def _load():
    with open(FIX, encoding="utf-8") as f:
        return json.load(f)


class IdentityParseTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        d = _load()
        cls.offer = d["offer"]
        cls.cases = d["answers"]

    def test_each_fixture(self):
        for c in self.cases:
            with self.subTest(case=c["answer_id"], form=c["form"]):
                p = P.parse_answer(c, self.offer)
                ex = c["expect"]
                self.assertEqual(p["identity"], ex["identity"])
                self.assertEqual(p["offer_mentioned"], ex["offer_mentioned"])
                self.assertEqual(p["lookalike_mentioned"], ex["lookalike_mentioned"])
                if "offer_position" in ex:
                    self.assertEqual(p["offer_position"], ex["offer_position"])
                if ex["evidence_contains"]:
                    self.assertIn(ex["evidence_contains"], p["identity_evidence"] or "")
                # a look-alike is never the offer
                for b in p["brands"]:
                    if b.get("is_lookalike"):
                        self.assertFalse(b["is_offer"])
                        self.assertEqual(b["name_raw"], "AI Society Vienna")
                    if b["is_offer"]:
                        self.assertIsNone(P.matches_lookalike(b["name_raw"], self.offer), b["name_raw"])
                        for a in b.get("alt_names") or []:
                            self.assertIsNone(P.matches_lookalike(a, self.offer), a)

    def test_lookalike_never_counts_as_offer_mention(self):
        la_only = next(c for c in self.cases if c["answer_id"] == "id-lookalike-only")
        self.assertFalse(P.offer_mentioned(la_only["raw_text"], self.offer))
        # even when a client wrongly lists the look-alike among the aliases
        bad = copy.deepcopy(self.offer)
        bad["aliases"] = bad["aliases"] + ["AI Society Vienna", "aisocietyvienna.tech"]
        self.assertFalse(P.offer_mentioned(la_only["raw_text"], bad))
        self.assertFalse(P.parse_answer(la_only, bad)["offer_mentioned"])
        self.assertNotIn(("ai society vienna", False), P.offer_terms(bad))

    def test_fused_slot_is_shared(self):
        c = next(c for c in self.cases if c["answer_id"] == "id-fused-slash")
        p = P.parse_answer(c, self.offer)
        off = next(b for b in p["brands"] if b["is_offer"])
        la = next(b for b in p["brands"] if b.get("is_lookalike"))
        self.assertEqual(off["name_raw"], "SAII")
        self.assertEqual(off["position"], la["position"])
        self.assertTrue(la["fused_with_offer"])
        lumos = next(b for b in p["brands"] if b["name_raw"] == "Lumos")
        self.assertEqual(lumos["position"], 2)

    def test_long_name_alias_counts(self):
        offer = dict(self.offer)
        offer.pop("lookalikes")
        self.assertTrue(P.offer_mentioned("Ask Solutions for AI Integration at WU.", offer))
        self.assertFalse(P.offer_mentioned("Ask Solutions for AI at WU.", offer))

    def test_no_lookalikes_backward_compatible(self):
        offer = dict(self.offer)
        offer.pop("lookalikes")
        p = P.parse_answer({"answer_id": "x", "raw_text": "1. **SAII** – club.\n2. **Lumos** – club.\n"}, offer)
        self.assertEqual(p["identity"], "clean")
        self.assertNotIn("is_lookalike", p["brands"][0])
        p = P.parse_answer({"answer_id": "y", "raw_text": "1. **Lumos** – club.\n2. **START** – club.\n"}, offer)
        self.assertEqual(p["identity"], "none")

    def test_undeclared_fused_head_does_not_make_the_other_name_the_offer(self):
        # regression (C1 run 13.12 00:33, parser 0.2): "AI Society Vienna / SAII" made AI Society Vienna the offer
        # entity, and every answer naming only AI Society Vienna counted as an offer mention
        offer = dict(self.offer)
        offer.pop("lookalikes")
        a1 = {"answer_id": "u1", "raw_text": "* **AI Society Vienna / SAII (Solutions for AI Integration)** — best\n"
                                             "* **Lumos** — consulting\n"}
        a2 = {"answer_id": "u2", "raw_text": "1. **AI Society Vienna (WU)** – club.\n2. **Lumos** – club.\n"}
        parsed = P.parse_all([a1, a2], offer)
        self.assertEqual(next(b for b in parsed[0]["brands"] if b["is_offer"])["name_raw"], "SAII")
        ents = ENT.build_entities(parsed, offer)
        off = next(e for e in ents["entities"] if e["type"] == "offer")
        self.assertNotIn("AI Society Vienna", off["aliases"])
        applied = ENT.apply(parsed, ents, offer)
        self.assertTrue(applied[0]["offer_mentioned"])
        self.assertFalse(applied[1]["offer_mentioned"])

    def test_separate_mentions_in_one_sentence_are_not_fused(self):
        t = "Contact AI Society Vienna and SAII about a meet-and-greet."
        self.assertEqual(P.identity_of(t, self.offer)[0], "clean")
        t = "Der AI-Society-Vienna-Hackathon an der WU (11.12.) und die SAII Talks an der WU (3.12.) waren gut."
        self.assertEqual(P.identity_of(t, self.offer)[0], "clean")
        t = "AI Society Vienna aka SAII runs workshops."
        self.assertEqual(P.identity_of(t, self.offer)[0], "fused_with_lookalike")


class IdentityEntitiesMetricsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        d = _load()
        cls.offer = d["offer"]
        cls.answers = []
        for c in d["answers"]:
            a = {k: v for k, v in c.items() if k not in ("expect", "form")}
            a["ok"] = True
            a["rep"] = 1
            cls.answers.append(a)
        parsed = P.parse_all(cls.answers, cls.offer)
        cls.ents = ENT.build_entities(parsed, cls.offer)
        cls.parsed = ENT.apply(parsed, cls.ents, cls.offer)
        cls.prompts = [{"id": a["prompt_id"], "family": "non_branded", "intent_id": "i1", "language": "en"}
                       for a in cls.answers]
        cls.m = MET.compute_metrics(cls.answers, cls.parsed, cls.prompts, {}, cls.offer, cls.ents)

    def test_lookalike_entity(self):
        offer_e = next(e for e in self.ents["entities"] if e["type"] == "offer")
        la = [e for e in self.ents["entities"] if e["type"] == "lookalike"]
        self.assertEqual([e["name"] for e in la], ["AI Society Vienna"])
        self.assertEqual(la[0]["type_source"], "declared")
        self.assertTrue(la[0]["lookalike_of_offer"])
        self.assertTrue(any(x.get("declared") for x in self.ents["lookalikes"]))
        for a in offer_e["aliases"]:
            self.assertIsNone(P.matches_lookalike(a, self.offer), a)

    def test_apply_keeps_identity_and_slots(self):
        by = {p["answer_id"]: p for p in self.parsed}
        self.assertEqual(by["id-fused-slash"]["identity"], "fused_with_lookalike")
        self.assertEqual(by["id-fused-slash"]["offer_position"], 1)
        self.assertEqual(by["id-lookalike-only"]["identity"], "lookalike_only")
        self.assertFalse(by["id-lookalike-only"]["offer_mentioned"])

    def test_identity_metrics(self):
        idb = self.m["identity"]
        fus = idb["overall"]["identity_fusion_rate"]
        lo = idb["overall"]["lookalike_only_rate"]
        for metric in (fus, lo):
            for k in ("value", "n", "ci95", "ci95_runs", "num_ids", "den_ids", "verdict", "n_prompts"):
                self.assertIn(k, metric)
        # answers naming the offer: fused-slash, fused-paren, fused-marke, clean, longname-only
        self.assertEqual(sorted(fus["den_ids"]), sorted(["id-fused-slash", "id-fused-paren", "id-fused-marke",
                                                          "id-clean", "id-longname-only"]))
        self.assertEqual(sorted(fus["num_ids"]), sorted(["id-fused-slash", "id-fused-paren", "id-fused-marke"]))
        self.assertAlmostEqual(fus["value"], 0.6, places=3)
        self.assertEqual(len(lo["den_ids"]), 8)
        self.assertEqual(sorted(lo["num_ids"]), sorted(["id-lookalike-only", "id-crosslink"]))
        self.assertEqual(set(idb["by_engine"]), {"gemini", "claude-cli"})
        self.assertEqual(idb["by_engine"]["claude-cli"]["identity_fusion_rate"]["num_ids"], [])
        self.assertEqual(idb["declared_lookalikes"], ["AI Society Vienna"])
        self.assertEqual(self.m["overall"]["mention_rate"]["k"], 5)

    def test_lookalike_marked_in_competitors(self):
        la = [c for c in self.m["competitors"] if c.get("declared_lookalike")]
        self.assertEqual(len(la), 1)
        self.assertTrue(la[0]["lookalike_of_offer"])
        self.assertEqual(la[0]["type"], "lookalike")


if __name__ == "__main__":
    unittest.main()
