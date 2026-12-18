"""D3a: stages 1-3 of Fedor's schema (page phrases, alternatives, question types). No model calls, no network."""
import copy
import json
import tempfile
import unittest
from pathlib import Path

from geolab import alternatives as A
from geolab import prompts as P
from geolab.recognise import add_page_phrases, check_page_phrases, phrase_in_text
from geolab.sources import search as S

FIX = Path(__file__).parent / "fixtures" / "d3a"
DRAFT = Path(__file__).resolve().parents[1] / "data" / "drafts" / "loffice-delphi-meetingraum"

PAGE = ("Besprechungsräume in Wien 1070\nDelphi Meetingraum\nEUR 60 / Std. (zzgl. USt.)\n"
        "Bis zu 8 Personen | Kreativer Fokusraum\nAbgetrennter Raum mit Kreidetisch.\nSchottenfeldgasse 85, 1070 Wien\n")


def base_offer():
    return {"url": "https://offer.example/meeting", "final_url": "https://offer.example/meeting", "domain": "offer.example",
            "name": "Testraum", "short_name": "Testraum", "aliases": ["Testraum", "offer.example"],
            "category": "meeting room", "category_key": "meeting_room",
            "market": {"city": "Vienna", "country": "AT", "segment": "B2B"}, "market_label": "meeting room in Vienna",
            "languages": ["de", "en"], "unique_features": ["Kreidetisch", "chalk table"],
            "pages": [{"url": "https://offer.example/meeting", "status": 200, "chars": len(PAGE), "text_path": "pages/0.txt"}],
            "criteria": [{"id": "k1", "name": "capacity", "value": "6 persons", "phrase_id": "ph1"}],
            "page_phrases": [{"id": "ph1", "text": "Bis zu 8 Personen", "url": "https://offer.example/meeting", "criterion": "capacity"}],
            "lookalikes": ["Testraum Graz"]}


JOBS = {"intents": [{"id": "i1", "name": "find"}, {"id": "i2", "name": "compare"}, {"id": "i3", "name": "book"}]}


def html(body, title="t"):
    return f"<html><head><title>{title}</title></head><body>{body}</body></html>"


class FakeFetch:
    def __init__(self, pages):
        self.pages = pages
        self.calls = []

    def __call__(self, url, timeout=15):
        self.calls.append(url)
        if url not in self.pages:
            return {"status": 404, "final_url": url, "text": "", "error": None}
        st, body = self.pages[url]
        return {"status": st, "final_url": url, "text": body, "error": None}


class FakeLLM:
    def __init__(self, replies):
        self.replies = list(replies)
        self.calls = []

    def __call__(self, purpose, prompt, schema_hint="", **kw):
        self.calls.append((purpose, kw))
        r = self.replies.pop(0)
        if isinstance(r, Exception):
            raise r
        return r


class TestPagePhrases(unittest.TestCase):
    def test_phrase_in_text_normalises_whitespace_and_case(self):
        self.assertTrue(phrase_in_text("bis zu  8\npersonen", PAGE))
        self.assertFalse(phrase_in_text("bis zu 9 Personen", PAGE))
        self.assertFalse(phrase_in_text("", PAGE))

    def test_rules_build_phrases_that_are_on_the_page(self):
        o = add_page_phrases(base_offer(), [PAGE], llm=None, requested_url="https://offer.example/meeting")
        names = {c["name"] for c in o["criteria"]}
        self.assertTrue({"price", "capacity", "booking_unit", "location"} <= names, names)
        self.assertEqual(check_page_phrases(o, [PAGE]), [])
        self.assertEqual(o["requested_url"], "https://offer.example/meeting")
        self.assertTrue(o["page_phrases_check"]["ok"])

    def test_model_phrase_not_on_page_is_dropped(self):
        llm = FakeLLM([{"criteria": [
            {"name": "price", "value": "60 EUR/h", "phrase": "EUR 60 / Std. (zzgl. USt.)", "url": "https://offer.example/meeting"},
            {"name": "capacity", "value": "6", "phrase": "Platz für sechs Personen", "url": "https://offer.example/meeting"}]}])
        o = add_page_phrases(base_offer(), [PAGE], llm=llm)
        self.assertEqual(o["criteria_by"], "llm")
        self.assertEqual(o["page_phrases_dropped"], 1)
        self.assertEqual([p["text"] for p in o["page_phrases"]], ["EUR 60 / Std. (zzgl. USt.)"])
        self.assertEqual(o["criteria"][0]["phrase_id"], o["page_phrases"][0]["id"])

    def test_check_detects_tampered_phrase_and_orphan_criterion(self):
        o = base_offer()
        o["page_phrases"][0]["text"] = "Bis zu 12 Personen"
        o["criteria"].append({"id": "k2", "name": "price", "value": "x", "phrase_id": "ph9"})
        probs = check_page_phrases(o, [PAGE])
        self.assertEqual(len(probs), 2, probs)

    def test_check_reads_draft_folder(self):
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "pages").mkdir()
            (Path(d) / "pages" / "0.txt").write_text(PAGE, encoding="utf-8")
            self.assertEqual(check_page_phrases(base_offer(), d), [])


class TestSearchAdapters(unittest.TestCase):
    def test_claude_websearch_parses_and_drops_bad_urls(self):
        llm = FakeLLM([{"candidates": [{"url": "https://a.example/room", "name": "A", "reason": "6 people"},
                                       {"url": "javascript:alert(1)", "name": "bad"},
                                       {"url": "https://a.example/room#x", "name": "dup"}]}])
        out = S.ClaudeWebSearch(llm=llm).search(["q1"], 8, {"criteria": []})
        self.assertEqual([r["url"] for r in out["results"]], ["https://a.example/room"])
        self.assertEqual(out["calls"], 1)
        self.assertEqual(llm.calls[0][1].get("web"), True)
        self.assertTrue(out["notes"])

    def test_apify_fixture_reads_saved_dataset(self):
        ad = S.get_adapter("apify-fixture", path=FIX / "apify_google_search.json")
        out = ad.search(["Meetingraum mieten Wien stundenweise 6 Personen", "meeting room hourly Vienna 6 people"], 5)
        urls = [r["url"] for r in out["results"]]
        self.assertIn("https://alpha.example/raeume/besprechung", urls)
        self.assertEqual(len(urls), len(set(urls)))
        self.assertEqual(out["calls"], 0)

    def test_apify_dry_run_never_calls_out(self):
        ad = S.ApifyFixture(path=FIX / "missing.json")
        dr = ad.dry_run(["a", "b", "c"], 10)
        self.assertFalse(dr["called_out"])
        self.assertEqual(dr["results_expected_max"], 30)
        self.assertEqual(dr["input"]["queries"], "a\nb\nc")
        self.assertIn("not verified", dr["cost_note"])

    def test_manual(self):
        out = S.get_adapter("manual", urls=["https://x.example/r", "not a url", {"url": "https://y.example/r", "name": "Y"}]).search()
        self.assertEqual(len(out["results"]), 2)
        self.assertEqual(len(out["notes"]), 1)

    def test_unknown_adapter(self):
        with self.assertRaises(ValueError):
            S.get_adapter("bing")


ALPHA = html("<h1>Raum Alpha</h1><p>Besprechungsraum für 6 Personen</p><p>40 EUR pro Stunde</p><p>1040 Wien</p>", "Alpha")
BETA = html("<h1>Beta Rooms</h1><p>Meeting room for up to 6 people</p><p>35 EUR per hour</p>", "Beta")
GAMMA = html("<h1>Gamma Lounge</h1><p>Rooftop bar, no rooms</p>", "Gamma")


class TestAlternatives(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.d = Path(self.tmp.name)
        (self.d / "offer.json").write_text(json.dumps(base_offer()), encoding="utf-8")

    def tearDown(self):
        self.tmp.cleanup()

    def _run(self, urls, pages, verdicts, **kw):
        llm = FakeLLM([{"candidates": verdicts}])
        return A.run_for_draft(self.d, adapter="manual", manual_urls=urls, llm=llm, fetch=FakeFetch(pages), **kw), llm

    def test_basis_verified_not_on_page_unfetchable_and_not_substitute(self):
        urls = ["https://alpha.example/raeume/besprechung", "https://beta.example/rooms", "https://down.example/room",
                "https://gamma.example/bar"]
        pages = {urls[0]: (200, ALPHA), urls[1]: (200, BETA), urls[3]: (200, GAMMA)}
        verdicts = [
            {"index": 1, "is_substitute": True, "name": "Raum Alpha", "facts": {"capacity": "6", "price": "40 EUR/h"},
             "fact_phrases": {"capacity": "Besprechungsraum für 6 Personen", "price": "40 EUR pro Stunde mit Kaffee"},
             "basis": "Besprechungsraum für 6 Personen"},
            {"index": 2, "is_substitute": True, "name": "Beta Rooms", "facts": {"capacity": "6"},
             "basis": "Ideal meeting room for teams of six"},
            {"index": 3, "is_substitute": False, "name": "Gamma", "why_not": "a bar"}]
        doc, llm = self._run(urls, pages, verdicts)
        alts = {a["url"]: a for a in doc["alternatives"]}
        a, b, down = alts[urls[0]], alts[urls[1]], alts[urls[2]]
        self.assertTrue(a["verified"])
        self.assertFalse(a["basis_not_verified"])
        self.assertEqual([p["fact"] for p in a["page_phrases"]], ["capacity"])
        self.assertEqual(a["fact_phrases_not_on_page"], ["price"])
        self.assertTrue(b["basis_not_verified"])
        self.assertFalse(b["verified"])
        self.assertEqual(b["status"], "proposed")
        self.assertIn("basis phrase not found", b["note"])
        self.assertEqual(down["fetch_status"], 404)
        self.assertFalse(down["verified"])
        self.assertIn("not verified", down["note"])
        self.assertNotIn(urls[3], alts)
        self.assertTrue(any("not a substitute" in x["reason"] for x in doc["search"]["candidates_dropped"]))
        self.assertTrue(all(x["status"] == "proposed" for x in doc["alternatives"]))
        self.assertEqual([x["offer_id"] for x in doc["alternatives"]], ["alt-01", "alt-02", "alt-03"])
        self.assertEqual(len(llm.calls), 1)  # one batched verification call
        self.assertEqual(A.load(self.d)["alternatives"][0]["offer_id"], "alt-01")
        self.assertEqual(A.check_basis(doc, self.d), [])

    def test_lookalike_never_alternative(self):
        urls = ["https://graz.example/testraum-graz", "https://alpha.example/raeume/besprechung"]
        res = [{"url": urls[0], "title": "Testraum Graz meeting room", "reason": "", "query": "", "rank": 1},
               {"url": urls[1], "title": "Raum Alpha", "reason": "", "query": "", "rank": 2}]
        kept, dropped = A.filter_candidates([S._result(**{k: r[k] for k in ("url",)}, title=r["title"]) for r in res],
                                            base_offer())
        self.assertEqual([k["url"] for k in kept], [urls[1]])
        self.assertIn("look-alike", dropped[0]["reason"])
        # a look-alike that only the model names is dropped too
        pages = {urls[1]: (200, ALPHA)}
        verdicts = [{"index": 1, "is_substitute": True, "name": "Testraum Graz", "basis": "Besprechungsraum für 6 Personen"}]
        doc, _ = self._run([urls[1]], pages, verdicts)
        self.assertEqual(doc["alternatives"], [])
        self.assertEqual(doc["lookalikes"], ["Testraum Graz"])

    def test_own_domain_marketplace_and_cap_dropped(self):
        res = S.ApifyFixture(path=FIX / "apify_google_search.json").search(
            ["Meetingraum mieten Wien stundenweise 6 Personen", "meeting room hourly Vienna 6 people"], 5)["results"]
        kept, dropped = A.filter_candidates(res, base_offer(), max_candidates=1)
        reasons = " ".join(x["reason"] for x in dropped)
        self.assertEqual(len(kept), 1)
        self.assertIn("own domain", reasons)
        self.assertIn("marketplace", reasons)
        self.assertIn("max_candidates", reasons)

    def test_rules_mode_and_fixture_adapter_without_model(self):
        (self.d / "apify_search_fixture.json").write_text((FIX / "apify_google_search.json").read_text(), encoding="utf-8")
        pages = {"https://alpha.example/raeume/besprechung": (200, ALPHA), "https://beta.example/rooms": (200, BETA)}
        doc = A.run_for_draft(self.d, adapter="apify-fixture", fetch=FakeFetch(pages),
                              queries=["Meetingraum mieten Wien stundenweise 6 Personen", "meeting room hourly Vienna 6 people"])
        self.assertEqual(doc["verify"]["by"], "rules")
        self.assertEqual(doc["model_calls"], 0)
        self.assertEqual(len(doc["alternatives"]), 2)
        self.assertTrue(all(a["verified"] for a in doc["alternatives"]))

    def test_dry_run_returns_plan(self):
        dr = A.run_for_draft(self.d, adapter="apify-fixture", dry_run=True)
        self.assertTrue(dr["dry_run"])
        self.assertFalse(dr["called_out"])
        self.assertFalse((self.d / "alternatives.json").exists())

    def test_max_calls_falls_back_to_rules(self):
        pages = {"https://alpha.example/raeume/besprechung": (200, ALPHA)}
        doc = A.run_for_draft(self.d, adapter="manual", manual_urls=list(pages), llm=FakeLLM([]), fetch=FakeFetch(pages),
                              max_calls=0)
        self.assertEqual(doc["verify"]["by"], "rules")
        self.assertIn("max_calls", doc["verify"]["error"])

    def test_js_page_kept_unverified(self):
        pages = {"https://js.example/rooms": (200, html("<div id='app'></div>"))}
        doc, _ = self._run(list(pages), pages, [])
        a = doc["alternatives"][0]
        self.assertFalse(a["verified"])
        self.assertIn("JavaScript", a["note"])

    def test_home_page_replaced_by_room_page(self):
        home = html("<a href='https://alpha.example/meetingraum'>Meetingräume und Preise</a><p>Willkommen</p>")
        pages = {"https://alpha.example/": (200, home), "https://alpha.example/meetingraum": (200, ALPHA)}
        doc, _ = self._run(["https://alpha.example/"], pages,
                           [{"index": 1, "is_substitute": True, "name": "Alpha", "basis": "Besprechungsraum für 6 Personen"}])
        a = doc["alternatives"][0]
        self.assertEqual(a["url"], "https://alpha.example/meetingraum")
        self.assertEqual(a["requested_url"], "https://alpha.example/")
        self.assertTrue(a["verified"])

    def test_hash_status_and_merge(self):
        pages = {"https://alpha.example/raeume/besprechung": (200, ALPHA), "https://gamma.example/bar": (200, GAMMA)}
        doc, _ = self._run(list(pages), pages,
                           [{"index": 1, "is_substitute": True, "name": "Alpha", "basis": "Besprechungsraum für 6 Personen"},
                            {"index": 2, "is_substitute": False, "why_not": "bar"}])
        h0 = A.alternatives_hash(doc)
        self.assertEqual(h0, A.alternatives_hash(copy.deepcopy(doc)))
        A.set_status(doc, "alt-01", "confirmed", "lead-demo", "ok")
        self.assertNotEqual(h0, A.alternatives_hash(doc))
        with self.assertRaises(ValueError):
            A.set_status(doc, "alt-01", "maybe", "x")
        # merge: the dropped URL is not fetched again, ids continue
        fetch = FakeFetch({**pages, "https://beta.example/rooms": (200, BETA)})
        llm = FakeLLM([{"candidates": [{"index": 1, "is_substitute": True, "name": "Beta",
                                        "basis": "Meeting room for up to 6 people"}]}])
        doc2 = A.run_for_draft(self.d, adapter="manual", llm=llm, fetch=fetch, merge=True,
                               manual_urls=["https://gamma.example/bar", "https://beta.example/rooms"])
        self.assertNotIn("https://gamma.example/bar", fetch.calls)
        self.assertEqual([a["offer_id"] for a in doc2["alternatives"]], ["alt-01", "alt-02"])
        self.assertEqual(len(doc2["search_rounds"]), 2)

    def test_refilter_renumbers_and_keeps_texts(self):
        doc = {"alternatives": [
            {"offer_id": "alt-01", "url": "https://workin.space/x", "domain": "workin.space", "name": "M", "status": "proposed"},
            {"offer_id": "alt-02", "url": "https://beta.example/rooms", "domain": "beta.example", "name": "B", "status": "proposed"}],
            "search": {"candidates_dropped": []}}
        (self.d / "alt_pages").mkdir()
        (self.d / "alt_pages" / "alt-01.txt").write_text("market", encoding="utf-8")
        (self.d / "alt_pages" / "alt-02.txt").write_text("beta text", encoding="utf-8")
        A.refilter(doc, base_offer(), self.d)
        self.assertEqual([a["offer_id"] for a in doc["alternatives"]], ["alt-01"])
        self.assertEqual((self.d / "alt_pages" / "alt-01.txt").read_text(encoding="utf-8"), "beta text")
        self.assertFalse((self.d / "alt_pages" / "alt-02.txt").exists())

    def test_search_queries_have_no_brand(self):
        o = base_offer()
        for q in A.search_queries(o):
            self.assertNotIn("Testraum", q)
            self.assertTrue("Wien" in q or "Vienna" in q)


ALTS = {"lookalikes": ["Testraum Graz"], "alternatives": [
    {"offer_id": "alt-01", "name": "Raum Alpha - Besprechung", "short_name": "Raum Alpha", "status": "proposed",
     "fetch_status": 200, "verified": True},
    {"offer_id": "alt-02", "name": "Beta Rooms", "status": "proposed", "fetch_status": 200, "verified": True},
    {"offer_id": "alt-03", "name": "Testraum Graz", "status": "proposed", "fetch_status": 200, "verified": True},
    {"offer_id": "alt-04", "name": "Down Rooms", "status": "proposed", "fetch_status": 404, "verified": False}]}


class TestQuestionTypes(unittest.TestCase):
    def test_types_flags_and_family(self):
        ps = P.generate_by_question_type(base_offer(), JOBS, ALTS, per_type="demo_reduced")
        self.assertEqual(len(ps), 20)
        for p in ps:
            self.assertIn(p["question_type"], P.QUESTION_TYPES)
            if p["question_type"] in P.BRANDED_TYPES:
                self.assertTrue(p["branded"])
                self.assertEqual(p["family"], p["question_type"])
                self.assertTrue(p["needs_confirmed_alternative"])
                self.assertIn(p["alternative_id"], ("alt-01", "alt-02"))  # never the look-alike, never unfetchable
                self.assertIn("Testraum", p["text"])
            else:
                self.assertFalse(p["branded"])
                self.assertEqual(p["family"], "non_branded")
                for t in ("Testraum", "offer.example", "Raum Alpha", "Beta Rooms", "Kreidetisch"):
                    self.assertNotIn(t.lower(), p["text"].lower())
        unb = [p for p in ps if not p["branded"]]
        self.assertEqual(len(unb), 16)
        self.assertEqual(sum(p["language"] == "de" for p in unb), 8)
        self.assertGreaterEqual(sum(p["short"] for p in unb), 4)
        self.assertTrue(all(P.check_typed_prompt(p, base_offer(), ALTS) == [] for p in ps))

    def test_check_flags_brand_feature_and_lookalike(self):
        o = base_offer()
        p = {"question_type": "condition", "branded": False, "family": "non_branded", "language": "en",
             "text": "meeting room Vienna with a Kreidetisch at Testraum"}
        probs = " ".join(P.check_typed_prompt(p, o, ALTS))
        self.assertIn("brand name", probs)
        self.assertIn("leading constraint", probs)
        q = {"question_type": "comparison", "branded": True, "family": "comparison", "language": "en",
             "text": "Testraum or Testraum Graz in Vienna?", "competitor": "Testraum Graz", "alternative_id": "alt-03",
             "needs_confirmed_alternative": True}
        self.assertIn("look-alike used as alternative", P.check_typed_prompt(q, o, ALTS))

    def test_model_output_checked_and_templates_fill(self):
        llm = FakeLLM([{"prompts": [
            {"question_type": "open_search", "language": "de", "intent_id": "i1", "text": "Meetingraum Wien zentral"},
            {"question_type": "open_search", "language": "de", "intent_id": "i1", "text": "Testraum Wien Preise"},
            {"question_type": "ranking", "language": "en", "intent_id": "i9", "text": "best meeting rooms in Graz"}]}])
        ps = P.generate_by_question_type(base_offer(), JOBS, ALTS, per_type={"open_search": 2, "ranking": 2}, llm=llm)
        texts = [p["text"] for p in ps]
        self.assertIn("Meetingraum Wien zentral", texts)
        self.assertNotIn("Testraum Wien Preise", texts)
        self.assertEqual(len(ps), 4)
        self.assertEqual(sum(p["source"] == "llm" for p in ps), 1)

    def test_finalise_branded(self):
        ps = P.generate_by_question_type(base_offer(), JOBS, ALTS, per_type={"comparison": 2, "single_choice": 2})
        alts = copy.deepcopy(ALTS)
        # nothing confirmed: blocked
        out = P.finalise_branded(ps, alts)
        self.assertTrue(all(p["blocked"] == "no confirmed alternative" for p in out))
        # alt-01 confirmed, alt-02 rejected: alt-02 prompts are retargeted to alt-01
        alts["alternatives"][0]["status"] = "confirmed"
        alts["alternatives"][1]["status"] = "rejected"
        out = P.finalise_branded({"prompts": ps}, alts)
        for p in out["prompts"]:
            self.assertFalse(p["needs_confirmed_alternative"])
            self.assertEqual(p["alternative_id"], "alt-01")
            self.assertIn("Raum Alpha", p["text"])
            self.assertNotIn("Beta Rooms", p["text"])
            self.assertEqual(P.check_typed_prompt(p, base_offer(), alts), [])
        self.assertEqual(out["needs_confirmed_alternative"], 0)
        # once confirmed, new generation is not flagged
        ps2 = P.generate_by_question_type(base_offer(), JOBS, alts, per_type={"comparison": 1})
        self.assertFalse(ps2[0]["needs_confirmed_alternative"])

    def test_presets(self):
        f = P.PRESETS["fedor_full"]
        self.assertEqual(f["engines"] * sum(f["per_type"].values()) * f["base_reps"], 864)
        self.assertEqual(f["engines"] * f["stability"]["prompts"] * f["stability"]["extra_reps"], 108)
        self.assertIn("width_first", P.PRESETS)
        self.assertEqual(set(P.PRESETS["width_first"]["per_type"]), set(P.QUESTION_TYPES))
        self.assertEqual(sum(P.PRESETS["demo_reduced"]["per_type"].values()), 20)
        ps = P.generate_by_question_type(base_offer(), JOBS, ALTS)  # default preset width_first
        self.assertEqual(len(ps), sum(P.PRESETS["width_first"]["per_type"].values()))

    def test_infer_question_type_for_old_prompts(self):
        self.assertEqual(P.infer_question_type({"family": "non_branded"}), "open_search")
        self.assertEqual(P.infer_question_type({"family": "comparison"}), "comparison")
        self.assertIsNone(P.infer_question_type({"family": "brand_probe"}))
        self.assertEqual(P.infer_question_type({"family": "non_branded", "question_type": "ranking"}), "ranking")

    def test_old_functions_unchanged(self):
        o = {"name": "Rochuspark", "domain": "rochuspark.at", "aliases": ["Rochuspark"], "category": "coworking space",
             "category_key": "coworking", "market": {"city": "Vienna", "country": "AT"}, "languages": ["de", "en"]}
        jobs = {"intents": [{"id": "i1"}, {"id": "i2"}]}
        doc = P.generate_prompts(o, jobs, n_non_branded=4, n_comparison=2, n_probe=2, competitors=["Impact Hub"])
        self.assertEqual(len(doc["prompts"]), 8)
        self.assertEqual({p["family"] for p in doc["prompts"]}, {"non_branded", "comparison", "brand_probe"})
        self.assertNotIn("question_type", doc["prompts"][0])
        self.assertEqual(P.check_prompt({"family": "non_branded", "language": "en", "text": "hi"}, o)[0], "fewer than 4 words")


class TestDemoDraft(unittest.TestCase):
    """The meeting-room draft on disk (data/drafts/loffice-delphi-meetingraum) is consistent."""

    @classmethod
    def setUpClass(cls):
        if not (DRAFT / "offer.json").exists():
            raise unittest.SkipTest("demo draft not present")
        cls.offer = json.loads((DRAFT / "offer.json").read_text(encoding="utf-8"))
        cls.alts = json.loads((DRAFT / "alternatives.json").read_text(encoding="utf-8"))
        # stage 3 output; lost with the 13.12 14:02 deletion and rebuilt only by the meeting-room run (R1 note)
        cls.prompts = (json.loads((DRAFT / "prompts.json").read_text(encoding="utf-8"))
                       if (DRAFT / "prompts.json").exists() else None)

    @unittest.skipUnless((DRAFT / "pages").is_dir(), "public repo: saved third-party page text is not published")
    def test_page_phrases_on_saved_pages(self):
        self.assertTrue(self.offer["page_phrases"])
        self.assertEqual(check_page_phrases(self.offer, DRAFT), [])

    @unittest.skipUnless((DRAFT / "alt_pages").is_dir(), "public repo: saved third-party page text is not published")
    def test_alternatives(self):
        alts = self.alts["alternatives"]
        verified = [a for a in alts if a["verified"]]
        self.assertTrue(5 <= len(verified) <= 8, len(verified))
        # before the person's step 1 every alternative is proposed; after it none is (E1, 13.12)
        if (DRAFT / "confirmation.json").exists():
            self.assertTrue(all(a["status"] in ("confirmed", "rejected") for a in alts))
        else:
            self.assertTrue(all(a["status"] == "proposed" for a in alts))
        self.assertEqual(A.check_basis(self.alts, DRAFT), [])
        self.assertTrue(all(a["domain"] != self.offer["domain"] for a in alts))

    def test_prompt_bank(self):
        if self.prompts is None:
            self.skipTest("draft prompts.json not on disk (stage 3 not re-run since the 13.12 deletion)")
        allp = self.prompts["prompts"]
        self.assertEqual(len(allp), 20)
        # stated exception (F8, 13.12): p02's text was lost in the 14:02 deletion; the draft keeps a record
        # without text, marked lost_in_incident. Exactly p02, nothing else, and it carries no text.
        lost = [p for p in allp if p.get("lost_in_incident")]
        self.assertEqual([p["id"] for p in lost], ["p02"])
        self.assertIsNone(lost[0]["text"])
        ps = [p for p in allp if not p.get("lost_in_incident")]
        self.assertEqual(len(ps), 19)
        unb = [p for p in ps if not p["branded"]]
        self.assertEqual(len(unb), 15)  # 16 planned, minus the lost p02
        self.assertEqual(sum(p["language"] == "de" for p in unb), 7)  # 8 planned; p02's language is lost with it
        self.assertGreaterEqual(sum(p["short"] for p in unb), 4)
        self.assertEqual(sum(p["question_type"] == "comparison" for p in ps), 2)
        self.assertEqual(sum(p["question_type"] == "single_choice" for p in ps), 2)
        for p in ps:
            self.assertEqual(P.check_typed_prompt(p, self.offer, self.alts), [], p["id"])
        # the person's gate is not ours: if it exists, it was written by the confirm command
        if (DRAFT / "confirmation.json").exists():
            conf = json.loads((DRAFT / "confirmation.json").read_text(encoding="utf-8"))
            self.assertTrue(conf.get("confirmed_by"))


if __name__ == "__main__":
    unittest.main()
