import glob
import json
import os
import unittest

os.environ.setdefault("GEOLAB_NO_LIVE", "1")

from geolab import parser  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
FIX = os.path.join(HERE, "fixtures", "b2")


def read_json(path):
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


OFFERS = read_json(os.path.join(FIX, "offers.json"))


def load_fixtures():
    out = []
    for f in sorted(glob.glob(os.path.join(FIX, "answers", "*.json"))):
        with open(f, encoding="utf-8") as fh:
            out.append(json.load(fh))
    return out


class TestFixtures(unittest.TestCase):
    def test_at_least_14_fixtures_in_three_languages(self):
        fx = load_fixtures()
        self.assertGreaterEqual(len(fx), 14)
        self.assertEqual({f["language"] for f in fx}, {"en", "de", "ru"})

    def test_fixture_parses(self):
        for fx in load_fixtures():
            with self.subTest(fx["name"]):
                offer = OFFERS[fx["offer"]]
                p = parser.parse_answer(fx["answer"], offer)
                e = fx["expected"]
                got = [parser.norm_key(b["name_raw"]) for b in p["brands"]]
                want = [parser.norm_key(x) for x in e["brands"]]
                self.assertEqual(p["list_style"], e["list_style"])
                self.assertEqual(p["offer_mentioned"], e["offer_mentioned"])
                if fx.get("known_miss"):
                    # documented recall miss: what is found must be correct and in order, nothing extra
                    self.assertEqual(got, [w for w in want if w in got])
                    self.assertLess(len(got), len(want))
                    continue
                self.assertEqual(got, want)
                self.assertEqual(p["offer_position"], e["offer_position"])
                self.assertEqual(p["offer_in_top3"], e["offer_position"] is not None and e["offer_position"] <= 3)
                self.assertEqual(p["offer_cited"], e["offer_cited"])
                if "cited_domains" in e:
                    self.assertEqual(p["cited_domains"], e["cited_domains"])
                self.assertEqual(parser.offer_mentioned(fx["answer"]["raw_text"], offer), e["offer_mentioned"])
                self.assertEqual(p["n_brands"], len(e["brands"]))
                self.assertEqual([b["position"] for b in p["brands"]], list(range(1, len(p["brands"]) + 1)))

    def test_parse_is_deterministic(self):
        fx = load_fixtures()[0]
        a = parser.parse_answer(fx["answer"], OFFERS[fx["offer"]])
        b = parser.parse_answer(fx["answer"], OFFERS[fx["offer"]])
        self.assertEqual(json.dumps(a, sort_keys=True), json.dumps(b, sort_keys=True))


class TestOfferMatching(unittest.TestCase):
    saii = OFFERS["saii"]

    def test_lookalikes_do_not_match(self):
        for txt in ["AI Society Vienna Tech is great", "SAIC runs workshops", "SAIIA and SAIIs",
                    "Solutions for AI Integration", "email us at info_saii_club", "the saiil project"]:
            with self.subTest(txt):
                self.assertFalse(parser.offer_mentioned(txt, self.saii))

    def test_matches(self):
        for txt in ["SAII runs hack nights", "Join saii today", "(SAII)", "SAII's events", "visit saii.at now",
                    "**SAII** – club", "Клуб SAII в Вене"]:
            with self.subTest(txt):
                self.assertTrue(parser.offer_mentioned(txt, self.saii))

    def test_url_alone_is_not_a_mention(self):
        self.assertFalse(parser.offer_mentioned("See https://saii.at/events for details.", self.saii))
        self.assertFalse(parser.offer_mentioned("Clubs exist ([saii.at](https://saii.at/x)).", self.saii))

    def test_diacritics_folded(self):
        m = OFFERS["mueller"]
        for txt in ["Muller Coworking is quiet", "MÜLLER COWORKING", "Mueller-Coworking", "Müller  Coworking"]:
            with self.subTest(txt):
                self.assertTrue(parser.offer_mentioned(txt, m))
        self.assertFalse(parser.offer_mentioned("Müller Bäckerei", m))

    def test_fold(self):
        self.assertEqual(parser.fold("Straße Müller ÉCOLE"), "strasse muller ecole")

    def test_short_alias_is_case_sensitive(self):
        offer = {"name": "Kinderhaus Wien", "aliases": ["KHW", "abc"]}
        self.assertTrue(parser.offer_mentioned("The KHW is good", offer))
        self.assertFalse(parser.offer_mentioned("the khw is good", offer))
        self.assertFalse(parser.offer_mentioned("abc", offer))  # short lowercase alias ignored


class TestEdgeCases(unittest.TestCase):
    def test_empty_and_failed_answer(self):
        p = parser.parse_answer({"answer_id": "x", "ok": False, "raw_text": None}, OFFERS["saii"])
        self.assertEqual(p["brands"], [])
        self.assertFalse(p["offer_mentioned"])
        self.assertFalse(p["ok"])

    def test_citations_field_and_dedup(self):
        a = {"answer_id": "x", "raw_text": "See [A](https://a.com/x) and https://a.com/x.",
             "citations": [{"url": "https://www.b.org/y", "title": "B"}, {"url": "https://a.com/x"}]}
        p = parser.parse_answer(a, OFFERS["saii"])
        self.assertEqual(p["cited_urls"], ["https://a.com/x", "https://www.b.org/y"])
        self.assertEqual(p["cited_domains"], ["a.com", "b.org"])

    def test_subdomain_counts_as_offer_cited(self):
        a = {"answer_id": "x", "raw_text": "Info: https://events.saii.at/hack"}
        self.assertTrue(parser.parse_answer(a, OFFERS["saii"])["offer_cited"])

    def test_price_and_generic_heads_filtered(self):
        txt = "- **Price:** €20\n- **~€15/day** cheap\n- **Tips**\n- **Fazit**\n- **Итог**\n- **McFit** gym"
        p = parser.parse_answer({"answer_id": "x", "raw_text": txt}, OFFERS["fithaus"])
        self.assertEqual([b["name_raw"] for b in p["brands"]], ["McFit"])


class TestRealAnswers(unittest.TestCase):
    """Real engine answers dropped by B1; checked by eye, these lines pin what the parser must keep."""

    def _load(self, name):
        path = os.path.join(HERE, "fixtures", "real_answers", name)
        if not os.path.exists(path):
            self.skipTest("real answer %s not present" % name)
        return read_json(path)

    offer = {"name": "Impact Hub Vienna", "aliases": ["Impact Hub"], "domain": "impacthub.net"}

    def test_gemini_p01(self):
        p = parser.parse_answer(self._load("gemini_p01.json"), self.offer)
        names = [b["name_raw"] for b in p["brands"]]
        for n in ["Impact Hub Vienna", "Das Packhaus", "Zoku Vienna", "Loffice Wien", "Sektor5"]:
            self.assertIn(n, names)
        for bad in ["Best Overall & Community-Focused", "Quick Practical Tips", "Price", "Best for", "Book"]:
            self.assertNotIn(bad, names)
        self.assertEqual(p["offer_position"], 1)

    def test_claude_p01_section_titles_and_tips_skipped(self):
        p = parser.parse_answer(self._load("claude-cli_p01.json"), self.offer)
        names = [b["name_raw"] for b in p["brands"]]
        self.assertEqual(names[:4], ["Regus", "Spaces", "Zoku Vienna", "The Social Hub Vienna"])
        self.assertFalse(any(n.startswith(("Good options", "Tips", "Prices", "Ask")) for n in names))
        self.assertIn("regus.com", p["cited_domains"])
        self.assertFalse(p["offer_mentioned"])

    def test_german_nested_attribute_bullets(self):
        p = parser.parse_answer(self._load("gemini_p02.json"), self.offer)
        names = [b["name_raw"] for b in p["brands"]]
        for bad in ["Zeiten", "Besonderheiten", "Tagespässe", "Preis"]:
            self.assertNotIn(bad, names)
        self.assertIn("Das Packhaus", names)


if __name__ == "__main__":
    unittest.main()
