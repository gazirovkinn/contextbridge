"""D2 (13.12): parser 0.4 against the first-place disagreements in eval/parser_accuracy.json (GAPS row 1):
dates, field labels and instructions are not brands; intro mentions rank after list items; an answer that
says it knows nothing about the offer names it without ranking it."""
import os
import unittest

os.environ.setdefault("GEOLAB_NO_LIVE", "1")

from geolab import entities, parser  # noqa: E402

OFFER = {"name": "SAII", "aliases": ["SAII", "Solutions for AI Integration"], "domain": "saii.at",
         "url": "https://saii.at", "lookalikes": ["AI Society Vienna"]}


def parse(text, aid="a-gemini-p01-r1"):
    return parser.parse_answer({"answer_id": aid, "prompt_id": "p01", "engine": "gemini", "ok": True,
                                "raw_text": text}, OFFER)


class TestNotBrands(unittest.TestCase):
    def test_dates_labels_instructions(self):
        for name in ("Dec 18", "Dec 24 and Jan 6", "Jänner 2027", "Eintritt", "Thema", "Info & Anmeldung",
                     "Als Nächstes", "Next Free Beginner Workshop", "Workshop „Wissenschaftlich Schreiben mit KI",
                     "BWL-Studierende ohne tiefen Coding-Hintergrund"):
            self.assertFalse(parser.is_brandlike(name, OFFER), name)
        self.assertFalse(parser.is_brandlike("Direkt auf saii.at nachsehen", OFFER))
        for name in ("SAII", "AI Society Vienna", "TU Wien", "Women in AI Austria", "innovAIte", "Lumos"):
            self.assertTrue(parser.is_brandlike(name, OFFER), name)

    def test_label_lines_do_not_lead_a_list(self):
        p = parse("**Dec 18**\n\n1. **Cursor Hackathon Vienna** - hands-on\n2. **SAII** - talks\n\n"
                  "- **Eintritt:** frei\n- **Thema:** KI\n")
        self.assertEqual(p["brands"][0]["name_raw"], "Cursor Hackathon Vienna")
        self.assertEqual(p["offer_position"], 2)


class TestIntroMentions(unittest.TestCase):
    def test_intro_mention_ranks_after_list(self):
        text = ("Which ones are best depends on whether you study at WU Vienna, TU Wien or Uni Wien.\n\n"
                "- **AI Society Vienna / SAII (Solutions for AI Integration)** — Best overall fit\n"
                "- **Lumos** — projects\n- **innovAIte** — startups\n")
        p = parse(text)
        self.assertTrue(p["brands"][0]["is_offer"] or p["brands"][0].get("is_lookalike"))
        self.assertEqual(p["offer_position"], 1)
        intro = [b["name_raw"] for b in p["brands"] if b.get("intro")]
        self.assertIn("WU Vienna", intro)
        self.assertGreater(next(b["position"] for b in p["brands"] if b["name_raw"] == "WU Vienna"), 3)
        ents = entities.build_entities([p], OFFER)
        q = entities.apply([p], ents, OFFER)[0]
        self.assertEqual(q["offer_position"], 1)  # apply keeps the intro rule

    def test_offer_in_intro_keeps_its_place(self):
        p = parse("SAII is the best fit for you.\n\n1. **Lumos** - projects\n2. **innovAIte** - startups\n")
        self.assertEqual(p["offer_position"], 1)


class TestOfferNotRecognised(unittest.TestCase):
    def test_echoed_offer_not_ranked(self):
        for text in ('I couldn\'t find what "SAII" refers to, so I can\'t compare it with TU Wien directly.\n\n'
                     "1. **TU Wien Academy** - courses\n2. **WU Executive Academy** - certificates\n",
                     "Ich konnte nichts zu SAII oder saii.at finden. Deshalb kann ich nichts sagen.\n\n"
                     "1. **SAE Institute Wien** - Schule\n2. **Direkt auf saii.at nachsehen.** Dort stehen Termine.\n"):
            p = parse(text, "a-claude-cli-p12-r1")
            self.assertTrue(p["offer_mentioned"])
            self.assertFalse(p["offer_recognised"])
            self.assertIsNone(p["offer_position"])
            self.assertFalse(any(b["is_offer"] for b in p["brands"]))
            self.assertEqual(p["identity"], "none")
            q = entities.apply([p], entities.build_entities([p], OFFER), OFFER)[0]
            self.assertTrue(q["offer_mentioned"])
            self.assertIsNone(q["offer_position"])

    def test_recognised_offer_ranked(self):
        p = parse("1. **SAII** - talks and workshops\n2. **Lumos** - projects\n")
        self.assertTrue(p["offer_recognised"])
        self.assertEqual(p["offer_position"], 1)


if __name__ == "__main__":
    unittest.main()
