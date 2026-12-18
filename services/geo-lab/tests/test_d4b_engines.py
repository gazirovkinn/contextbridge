"""D4b: adapters for Fedor's consumer surfaces (F5) and status / surface / collector on every adapter result.
No Apify, OpenAI or xAI call: fixtures, dry-run and injected transports only."""
import io
import json
import os
import unittest

os.environ["GEOLAB_NO_LIVE"] = "1"

from geolab import budget  # noqa: E402
from geolab.engines import ENGINE_NAMES, LiveDisabled, get_engine  # noqa: E402
from geolab.engines import apify_surfaces as A  # noqa: E402
from geolab.engines.base import STATUSES, make_result  # noqa: E402
from geolab.engines.mock import MockWorld  # noqa: E402
from tests.test_b1_core import B1Env  # noqa: E402
from tests.test_b1_engines import FakeXai  # noqa: E402

Q = "best student AI club in Vienna"


class TestStatusFields(B1Env):
    def test_make_result_defaults_and_explicit_status(self):
        r = make_result("claude-cli", "m", "q", "t")
        self.assertEqual((r["status"], r["surface"], r["collector"]), ("answered", "cli", "claude-cli"))
        r = make_result("gemini", "m", "q", ok=False, error="x")
        self.assertEqual((r["status"], r["collector"]), ("collection_error", "agy"))
        r = make_result("x", "m", "q", "t", ok=True, status="no_ai_block")
        self.assertFalse(r["ok"])
        r = make_result("x", "m", "q", "t", ok=False, status="links_not_extracted")
        self.assertTrue(r["ok"])

    def test_mock_produces_each_status(self):
        w = MockWorld.load()
        p = w.prompts[0]["text"]
        seen = {}
        for st in STATUSES:
            r = get_engine("mock", seed=1).ask(p, rep=1, force_status=st)
            seen[st] = r
            self.assertEqual(r["status"], st)
            self.assertEqual(r["ok"], st in ("answered", "links_not_extracted"))
            self.assertEqual((r["surface"], r["collector"]), ("mock", "fixture"))
        self.assertEqual(seen["no_ai_block"]["raw_text"], "")
        self.assertIsNone(seen["no_ai_block"]["error"])
        self.assertTrue(seen["collection_error"]["error"])
        self.assertEqual(seen["links_not_extracted"]["citations"], [])
        self.assertTrue(seen["links_not_extracted"]["raw_text"])
        m = get_engine("mock", seed=1, status_by_prompt={p: "no_ai_block"}, surface="consumer_web",
                       collector="fixture")
        r = m.ask(p, rep=1)
        self.assertEqual((r["status"], r["surface"]), ("no_ai_block", "consumer_web"))
        self.assertEqual(m.ask(w.prompts[1]["text"], rep=1)["status"], "answered")

    def test_grok_through_xai_adapter(self):
        r = get_engine("grok", transport=FakeXai()).ask("Which coworking in Vienna?")
        self.assertEqual((r["status"], r["surface"], r["collector"]), ("answered", "api", "xai-api"))

        def bad(req):
            raise TimeoutError("slow")
        r = get_engine("grok", transport=bad).ask("x")
        self.assertEqual(r["status"], "collection_error")
        with self.assertRaises(LiveDisabled):
            get_engine("grok").ask("x")


class TestApifySurfaces(B1Env):
    def test_registered(self):
        self.assertIn("chatgpt-search", ENGINE_NAMES)
        self.assertIn("google-aio", ENGINE_NAMES)

    def test_fixture_statuses(self):
        cg = get_engine("chatgpt-search")
        r = cg.ask(Q)
        self.assertEqual((r["status"], r["surface"], r["collector"]), ("answered", "consumer_web", "apify:zen-studio"))
        self.assertIn("Nordlicht AI Club", r["raw_text"])
        self.assertEqual(r["citations"][0]["url"], "https://nordlicht.example/")
        self.assertTrue(r["engine_meta"]["fixture"])
        self.assertEqual(cg.ask("AI workshops for beginners Vienna")["status"], "links_not_extracted")
        self.assertEqual(cg.ask("anything", prompt_id="p-error")["status"], "collection_error")
        self.assertEqual(cg.ask("anything", prompt_id="p-running")["status"], "not_finished")
        g = get_engine("google-aio")
        r = g.ask(Q)
        self.assertEqual((r["status"], r["collector"]), ("answered", "apify:kaleidoscopelabs"))
        self.assertEqual(r["citations"], [{"url": "https://nordlicht.example/", "title": "Nordlicht"}])
        nb = g.ask("AI club membership fee Vienna")
        self.assertEqual(nb["status"], "no_ai_block")  # no AI Overview block is not an error
        self.assertIsNone(nb["error"])
        self.assertFalse(nb["ok"])
        self.assertEqual(g.ask("something else")["status"], "no_ai_block")
        self.assertEqual(budget.calls_used(), 0)

    def test_dry_run_prints_request_and_billing_unit(self):
        for surface, actor_part, unit_part in (("chatgpt-search", "zen-studio", "ChatGPT answer"),
                                               ("google-aio", "kaleidoscopelabs", "no AI Overview")):
            buf = io.StringIO()
            r = get_engine(surface, mode="dry_run", out=buf).ask(Q)
            text = buf.getvalue()
            self.assertIn("would send", text)
            self.assertIn(actor_part, text)
            self.assertIn(unit_part, text)
            self.assertIn("Bearer <redacted>", text)
            self.assertIn(Q, text)
            self.assertEqual(r["status"], "not_finished")
            self.assertTrue(r["engine_meta"]["dry_run"])
        self.assertEqual(budget.calls_used(), 0)

    def test_live_refused_without_switch(self):
        with self.assertRaises(LiveDisabled):
            get_engine("chatgpt-search", mode="live").ask(Q)
        saved = os.environ.pop("GEOLAB_NO_LIVE", None)
        os.environ.pop("GEOLAB_ALLOW_APIFY", None)
        try:
            with self.assertRaises(LiveDisabled) as cm:
                get_engine("google-aio", mode="live").ask(Q)
            self.assertIn("GEOLAB_ALLOW_APIFY", str(cm.exception))
        finally:
            os.environ["GEOLAB_NO_LIVE"] = saved or "1"

    def test_injected_transport_and_parser(self):
        seen = []

        def t(req):
            seen.append(req)
            return [{"aiOverview": {"content": "X is good [x](https://x.example/a)"}}]
        r = get_engine("google-aio", mode="live", transport=t).ask(Q)
        self.assertEqual(r["status"], "answered")
        self.assertEqual(r["citations"][0]["url"], "https://x.example/a")
        self.assertEqual(seen[0]["body"]["queries"], [Q])
        self.assertNotIn("APIFY_TOKEN", json.dumps(r))

        def boom(req):
            raise OSError("network down")
        self.assertEqual(get_engine("chatgpt-search", mode="live", transport=boom).ask(Q)["status"],
                         "collection_error")
        self.assertEqual(A.parse_item("chatgpt-search", "junk")["status"], "collection_error")
        self.assertEqual(A.parse_item("chatgpt-search", {"answer": "  "})["status"], "collection_error")
        self.assertEqual(A.parse_item("google-aio", {"ai_overview": {}})["status"], "no_ai_block")

    def test_fixtures_are_labelled(self):
        for f in ("chatgpt_search_items.json", "google_aio_items.json", "claims_fixture.json"):
            d = json.loads((A.FIXTURE_DIR / f).read_text(encoding="utf-8"))
            self.assertIn("INVENTED FIXTURE", d["_note"])

    def test_docstring_says_live_check_needed(self):
        doc = A.__doc__
        for w in ("NOT VERIFIED", "field names", "access mode", "geography", "GEOLAB_ALLOW_APIFY"):
            self.assertIn(w, doc)


if __name__ == "__main__":
    unittest.main()
