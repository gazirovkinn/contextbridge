"""B3: offer recognition and technical readiness on saved fixture pages. No network, no model."""
import tempfile
import unittest
from pathlib import Path

from geolab import schemas
from geolab.readiness import AI_AGENTS, SCORE_RULE, check_site, score
from geolab.recognise import choose_pages, find_people, parse_html, recognise_offer

FIX = Path(__file__).parent / "fixtures" / "b3"

CLUB = {"https://naic.example/": "club_home.html", "https://naic.example/about-us/": "club_about.html",
        "https://naic.example/events": "club_events.html", "https://naic.example/join": "club_join.html",
        "https://naic.example/robots.txt": "robots_mixed.txt", "https://naic.example/sitemap.xml": "sitemap.xml"}
COWORK = {"https://werkbank.example/": "cowork_home.html", "https://werkbank.example/preise": "cowork_prices.html",
          "https://werkbank.example/robots.txt": "robots_block_search.txt"}
SPA = {"https://spa.example/": "spa_shell.html"}


def fake_fetch(site):
    calls = []

    def fetch(url, timeout=15):
        calls.append(url)
        f = site.get(url)
        if not f:
            return {"status": 404, "final_url": url, "headers": {}, "text": "Not found"}
        return {"status": 200, "final_url": url, "headers": {}, "text": (FIX / f).read_text(encoding="utf-8")}
    fetch.calls = calls
    return fetch


class RecogniseRules(unittest.TestCase):
    def setUp(self):
        self.fetch = fake_fetch(CLUB)
        self.tmp = tempfile.TemporaryDirectory()
        self.offer = recognise_offer("https://naic.example/", fetch=self.fetch, out_dir=self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_schema_valid(self):
        self.assertEqual(schemas.validate("offer", self.offer), [])
        self.assertEqual(self.offer["recognised_by"], "rules")

    def test_fields(self):
        o = self.offer
        self.assertEqual(o["name"], "NAIC")
        self.assertIn("naic.example", o["aliases"])
        self.assertIn("Neural AI Club Vienna", o["aliases"])
        self.assertEqual(o["market"]["city"], "Vienna")
        self.assertEqual(o["market"]["country"], "AT")
        self.assertEqual(o["languages"][:2], ["en", "de"])
        self.assertEqual(o["category_key"], "student_club")
        kinds = {c["kind"] for c in o["claims"]}
        self.assertTrue({"price", "event", "location", "contact"} <= kinds)
        self.assertTrue(any(c["value"] == "€10" for c in o["claims"]))

    def test_at_most_three_extra_pages_same_site(self):
        self.assertLessEqual(len(self.offer["pages"]), 4)
        for u in self.fetch.calls:
            self.assertTrue(u.startswith("https://naic.example/"))
        self.assertNotIn("https://naic.example/impressum", self.fetch.calls)

    def test_page_texts_written_and_redacted(self):
        t = (Path(self.tmp.name) / "pages" / "0.txt").read_text()
        self.assertTrue(t.startswith("Home"))
        self.assertNotIn("Anna Beispiel", t)
        self.assertNotIn("anna.beispiel@", t)
        self.assertIn("[person]", t)

    def test_redact_phone_and_mail(self):
        from geolab.recognise import redact
        out = redact("Kontakt: Mike Pöll mike.p@x.at, 0664/3327056, office@x.at, am 15.01.2027", {"Mike Pöll"})
        self.assertEqual(out, "Kontakt: [person] [email], [phone], office@x.at, am 15.01.2027")

    def test_no_people_anywhere(self):
        blob = repr({k: self.offer[k] for k in ("name", "aliases", "positioning", "claims", "audience")})
        for person in ("Anna Beispiel", "Lukas Muster", "anna.beispiel"):
            self.assertNotIn(person, blob)

    def test_find_people(self):
        pages = [parse_html((FIX / "club_home.html").read_text(), "https://naic.example/")]
        people = find_people(pages)
        self.assertIn("Anna Beispiel", people)
        self.assertIn("Lukas Muster", people)
        self.assertNotIn("Neural AI Club", " ".join(people))

    def test_people_patterns_and_brand_not_a_person(self):
        text = ("Kontakt: Teodora Nikolova teodora@x.at\nKonzept & Design: Erika Muster, studio\n"
                "Veranstalter: Coworking Rochuspark, Wien\nAdresse: Erdbergstrasse 10")
        people = find_people([{"text": text}], org_terms=["rochuspark"])
        self.assertEqual(people, {"Teodora Nikolova", "Erika Muster"})

    def test_focus_and_category_from_head(self):
        o = recognise_offer("https://naic.example/", fetch=fake_fetch(CLUB), focus="AI Hackathon")
        self.assertEqual(o["focus"], "AI Hackathon")
        self.assertEqual(o["category_key"], "student_club")   # 'club' in title/description beats 'workshop' counts

    def test_long_forms_only_when_stated(self):
        from geolab.recognise import long_forms
        self.assertEqual(long_forms("Welcome to the Neural AI Club Vienna. The NAIC runs events.", "NAIC"), ["Neural AI Club"])
        self.assertEqual(long_forms("Students of the Student AI Initiative (SAII) meet weekly.", "SAII"), ["Student AI Initiative"])
        self.assertEqual(long_forms("SAII is the AI club at WU Vienna.", "SAII"), [])
        self.assertIn("Neural AI Club", self.offer["aliases"])

    def test_choose_pages_by_link_text(self):
        p = parse_html((FIX / "club_home.html").read_text(), "https://naic.example/")
        chosen = choose_pages("https://naic.example/", p["links"])
        self.assertEqual(set(chosen), {"https://naic.example/join", "https://naic.example/events", "https://naic.example/about-us/"})


class RecogniseLLM(unittest.TestCase):
    def test_one_call_and_claim_verification(self):
        calls = []

        def llm(purpose, prompt, schema_hint=""):
            calls.append(purpose)
            self.assertIn("Never include names of individual people", prompt)
            for private in ("Anna Beispiel", "Lukas Muster", "anna.beispiel@"):
                self.assertNotIn(private, prompt)   # redacted before the text leaves the machine
            self.assertIn("office@naic.example", prompt)
            return {"name": "NAIC", "aliases": ["NAIC Vienna", "Anna Beispiel"], "category": "student AI club",
                    "category_key": "student_club", "topic": "AI",
                    "market": {"city": "Vienna", "country": "at", "segment": "students"}, "languages": ["en", "de"],
                    "audience": "students", "positioning": "Student AI club founded by Anna Beispiel.",
                    "claims": [{"kind": "price", "text": "Membership costs €10 per semester.", "value": "€10 per semester",
                                "source_url": "https://naic.example/join"},
                               {"kind": "price", "text": "Day pass", "value": "€99", "source_url": "https://naic.example/"},
                               {"kind": "other", "text": "Anna Beispiel is president", "value": "President",
                                "source_url": "https://naic.example/"}]}
        o = recognise_offer("https://naic.example/", llm=llm, fetch=fake_fetch(CLUB))
        self.assertEqual(calls, ["recognise"])
        self.assertEqual(o["recognised_by"], "llm")
        self.assertEqual([c["value"] for c in o["claims"]], ["€10 per semester"])  # invented and personal claims dropped
        self.assertEqual(o["claims_dropped_unverified"], 2)
        self.assertNotIn("Anna Beispiel", o["aliases"])
        self.assertNotIn("Anna Beispiel", o["positioning"])
        self.assertEqual(o["market"]["country"], "AT")

    def test_model_failure_falls_back_to_rules(self):
        def llm(purpose, prompt, schema_hint=""):
            raise RuntimeError("down")
        o = recognise_offer("https://naic.example/", llm=llm, fetch=fake_fetch(CLUB))
        self.assertEqual(o["recognised_by"], "rules")
        self.assertIn("llm_error", o)


class Readiness(unittest.TestCase):
    def test_club_site(self):
        r = check_site("https://naic.example/", fetch=fake_fetch(CLUB), evidence=[])
        self.assertEqual(schemas.validate("readiness", r), [])
        by = {c["id"]: c for c in r["checks"]}
        self.assertEqual(set(by), {"http_status", "robots_ai_bots", "sitemap", "llms_txt", "structured_data",
                                   "content_in_html", "meta_basics", "ai_firewall"})
        self.assertEqual(by["robots_ai_bots"]["status"], "warn")  # only training agents blocked
        agents = {a["token"]: a for a in by["robots_ai_bots"]["data"]["agents"]}
        self.assertFalse(agents["GPTBot"]["allowed_root"])
        self.assertTrue(agents["OAI-SearchBot"]["allowed_root"])
        self.assertFalse(agents["Google-Extended"]["allowed_root"])
        self.assertEqual(by["llms_txt"]["status"], "info")
        self.assertIn("no measurable effect per OtterlyAI experiment 1", by["llms_txt"]["detail"])
        self.assertEqual(by["ai_firewall"]["status"], "info")
        self.assertIn("not tested", by["ai_firewall"]["detail"])
        self.assertEqual(by["sitemap"]["status"], "pass")
        self.assertEqual(by["content_in_html"]["status"], "pass")
        self.assertIn("rule", by["content_in_html"]["data"])
        self.assertEqual(r["score_rule"], SCORE_RULE)
        # score: pass, warn, pass, pass, pass, pass -> (5 + 0.5)/6
        self.assertAlmostEqual(r["score"], round(5.5 / 6, 3))

    def test_blocked_search_agent_fails(self):
        r = check_site("https://werkbank.example/", fetch=fake_fetch(COWORK), evidence=[])
        by = {c["id"]: c for c in r["checks"]}
        self.assertEqual(by["robots_ai_bots"]["status"], "fail")
        self.assertIn("OAI-SearchBot", by["robots_ai_bots"]["detail"])
        self.assertEqual(by["sitemap"]["status"], "warn")
        self.assertEqual(by["meta_basics"]["status"], "warn")  # no canonical

    def test_client_rendered_shell(self):
        r = check_site("https://spa.example/", fetch=fake_fetch(SPA), evidence=[])
        by = {c["id"]: c for c in r["checks"]}
        self.assertEqual(by["content_in_html"]["status"], "fail")
        self.assertTrue(by["content_in_html"]["data"]["shell_signs"])
        self.assertEqual(by["robots_ai_bots"]["status"], "pass")  # robots.txt 404 = everything allowed
        self.assertEqual(by["structured_data"]["status"], "warn")

    def test_unreachable_site(self):
        def down(url, timeout=15):
            return {"status": 0, "final_url": url, "headers": {}, "text": "", "error": "timeout"}
        r = check_site("https://down.example/", fetch=down, evidence=[])
        by = {c["id"]: c for c in r["checks"]}
        self.assertEqual(by["http_status"]["status"], "fail")
        self.assertEqual(by["robots_ai_bots"]["status"], "fail")
        self.assertLess(r["score"], 0.5)

    def test_llms_wording_follows_evidence(self):
        ev = [{"id": "x", "tactic": "Adding llms.txt to your website", "verdict": "works", "result": "big lift", "url": "u"}]
        r = check_site("https://naic.example/", fetch=fake_fetch(CLUB), evidence=ev)
        llms = [c for c in r["checks"] if c["id"] == "llms_txt"][0]
        self.assertNotIn("no measurable effect", llms["detail"])
        self.assertIn("positive effect", llms["detail"])

    def test_score_rule(self):
        self.assertEqual(score([{"status": "pass"}, {"status": "fail"}, {"status": "info"}]), 0.5)
        self.assertIsNone(score([{"status": "info"}]))

    def test_agent_list_covers_vendors(self):
        vendors = {a["vendor"] for a in AI_AGENTS}
        for v in ("OpenAI", "Anthropic", "Google", "Perplexity", "Microsoft/Bing", "Apple", "Meta", "Amazon",
                  "Common Crawl", "ByteDance", "xAI"):
            self.assertIn(v, vendors)


if __name__ == "__main__":
    unittest.main()
