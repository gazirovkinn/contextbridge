"""B1: engines. Mock engine behaviour; every live adapter raises under GEOLAB_NO_LIVE=1;
claude/agy output parsers on canned output; xAI/OpenAI request builders and parsers against a mock transport."""
import json
import os
import unittest
from collections import Counter

os.environ["GEOLAB_NO_LIVE"] = "1"

from geolab import budget  # noqa: E402
from geolab.engines import LiveDisabled, get_engine  # noqa: E402
from geolab.engines import claude_cli, gemini_agy, openai_adapter, xai  # noqa: E402
from geolab.engines.base import extract_citations  # noqa: E402
from geolab.engines.mock import STYLES, MockWorld  # noqa: E402
from tests.test_b1_core import B1Env  # noqa: E402

P01 = "Which coworking spaces in Vienna are good for a single day of work?"
P02 = "Welche Coworking-Spaces in Wien eignen sich für einen einzelnen Arbeitstag?"
RESULT_KEYS = {"engine", "model", "ts", "seconds", "ok", "error", "prompt_text", "raw_text", "citations",
               "usage", "engine_meta", "status", "surface", "collector"}  # D4b: DESIGN 12.4 keys


class TestMock(B1Env):
    def test_world_shape(self):
        w = MockWorld.load()
        types = Counter(e["type"] for e in w.entities.values())
        self.assertGreaterEqual(types["direct"] + types["indirect"], 6)
        self.assertGreaterEqual(types["indirect"], 1)
        self.assertEqual(w.offer["domain"], "hivedesk.example")
        self.assertTrue(all("probs" in p for p in w.prompts))

    def test_result_keys_and_determinism(self):
        a = get_engine("mock", seed=7).ask(P01, rep=3)
        b = get_engine("mock", seed=7).ask(P01, rep=3)
        c = get_engine("mock", seed=8).ask(P01, rep=3)
        self.assertEqual(set(a), RESULT_KEYS)
        self.assertEqual(a["raw_text"], b["raw_text"])
        self.assertTrue(a["ok"])
        self.assertTrue(any(get_engine("mock", seed=8).ask(P01, rep=r)["raw_text"] != a["raw_text"]
                            for r in range(1, 5)) or c["raw_text"] != a["raw_text"])

    def test_counter_without_rep(self):
        m = get_engine("mock", seed=1)
        self.assertEqual(m.ask(P01)["engine_meta"]["rep"], 1)
        self.assertEqual(m.ask(P01)["engine_meta"]["rep"], 2)

    def test_styles_languages_and_aliases(self):
        m = get_engine("mock", seed=2)
        styles, alias_seen = Counter(), False
        for r in range(1, 150):
            res = m.ask(P01, rep=r)
            styles[res["engine_meta"]["style"]] += 1
            alias_seen |= "HiveDesk" in res["raw_text"] or "Hive Desk\n" in res["raw_text"] or "Hive Desk " in res["raw_text"]
        self.assertEqual(set(styles), set(STYLES))
        self.assertTrue(alias_seen)
        de = [m.ask(P02, rep=r)["raw_text"] for r in range(1, 10)]
        self.assertTrue(any(("Wien" in t or "Quellen" in t or "bietet" in t) for t in de))
        self.assertEqual(m.ask(P02, rep=1)["engine_meta"]["language"], "de")

    def test_table_and_numbered_render(self):
        m = get_engine("mock", seed=2)
        seen = {}
        for r in range(1, 200):
            res = m.ask(P01, rep=r)
            seen.setdefault(res["engine_meta"]["style"], res["raw_text"])
        self.assertIn("|---|", seen["table"])
        self.assertRegex(seen["numbered"], r"\n1\. \*\*")
        self.assertIn("### ", seen["headings"])
        self.assertRegex(seen["bulleted"], r"\n- \*\*")

    def test_true_probability_matches_frequency(self):
        m = get_engine("mock", seed=11)
        p = m.true_probability(P01)
        self.assertAlmostEqual(p, 0.55)
        n = 1500
        hits = sum("offer" in m.ask(P01, rep=r)["engine_meta"]["true_mentions"] for r in range(1, n + 1))
        self.assertLess(abs(hits / n - p), 4 * (p * (1 - p) / n) ** 0.5)

    def test_engine_shift_and_unknown_prompt(self):
        a, b = get_engine("mock"), get_engine("mock-b")
        self.assertLess(b.true_probability(P01), a.true_probability(P01))
        self.assertEqual(b.name, "mock-b")
        res = a.ask("Best place for a quiet laptop day in Vienna near Westbahnhof?", rep=1)
        self.assertTrue(res["ok"])
        self.assertAlmostEqual(a.true_probability("unknown prompt text"), 0.35)

    def test_probe_and_comparison(self):
        m = get_engine("mock", seed=4)
        probe = "What is Hive Desk Wien, what does it offer, how much does a day pass cost and when is the next event?"
        stale = 0
        for r in range(1, 60):
            res = m.ask(probe, rep=r)
            self.assertEqual(res["engine_meta"]["family"], "brand_probe")
            stale += any(f["status"] == "stale" for f in res["engine_meta"]["true_facts"])
        self.assertGreater(stale, 5)
        comp = m.ask("Hive Desk Wien or Loftwerk Coworking: which is better for a day pass?", rep=1)
        self.assertEqual(comp["engine_meta"]["family"], "comparison")
        self.assertIn(comp["engine_meta"]["true_winner"], ("offer", "competitor", "tie"))
        self.assertIn("Loftwerk Coworking", comp["raw_text"])

    def test_mock_does_not_log_calls(self):
        get_engine("mock").ask(P01)
        self.assertEqual(budget.calls_used(), 0)


class TestLiveAdaptersAreGated(B1Env):
    def test_all_live_adapters_raise_under_no_live(self):
        for name in ("claude-cli", "gemini", "xai", "openai"):
            with self.assertRaises(LiveDisabled, msg=name):
                get_engine(name).ask("hello")
        self.assertEqual(budget.calls_used(), 0)

    def test_xai_openai_need_explicit_allow(self):
        os.environ["GEOLAB_NO_LIVE"] = "0"
        try:
            os.environ.pop("GEOLAB_ALLOW_XAI", None)
            os.environ.pop("GEOLAB_ALLOW_OPENAI", None)
            with self.assertRaises(LiveDisabled):
                get_engine("xai").ask("hello")
            with self.assertRaises(LiveDisabled):
                get_engine("openai").ask("hello")
        finally:
            os.environ["GEOLAB_NO_LIVE"] = "1"
        self.assertEqual(budget.calls_used(), 0)

    def test_unknown_engine(self):
        with self.assertRaises(KeyError):
            get_engine("bing")


STREAM = "\n".join(json.dumps(x) for x in [
    {"type": "system", "subtype": "init", "model": "claude-sonnet-x", "tools": ["WebSearch"], "mcp_servers": [],
     "slash_commands": [], "skills": []},
    {"type": "assistant", "message": {"content": [{"type": "tool_use", "name": "WebSearch",
                                                   "input": {"query": "Vienna coworking day pass"}}]}},
    {"type": "user", "message": {"content": [{"type": "tool_result", "content":
        'Web search results for query: "x"\n\nLinks: [{"title":"A","url":"https://a.example/x"},{"title":"B","url":"https://b.example/"}]'}]}},
    {"type": "assistant", "message": {"content": [{"type": "text", "text": "Answer"}]}},
    {"type": "result", "subtype": "success", "is_error": False, "result":
        "Try **Loftwerk**.\n\nSources:\n- [A page](https://a.example/x)", "total_cost_usd": 0.03,
     "num_turns": 2, "usage": {"input_tokens": 100, "cache_read_input_tokens": 20, "output_tokens": 50}},
])


class TestClaudeCli(B1Env):
    def test_cmd_is_isolated(self):
        cmd = claude_cli.build_cmd()
        for flag in ("-p", "--safe-mode", "--strict-mcp-config", "--disable-slash-commands",
                     "--no-session-persistence", "--system-prompt", "--tools"):
            self.assertIn(flag, cmd)
        self.assertNotIn("--bare", cmd)
        self.assertEqual(cmd[cmd.index("--model") + 1], "sonnet")
        self.assertEqual(cmd[cmd.index("--tools") + 1], "WebSearch")
        self.assertNotIn("--mcp-config", cmd)
        helper = claude_cli.build_cmd(tools="")
        self.assertEqual(helper[helper.index("--tools") + 1], "")
        self.assertNotIn("--allowedTools", helper)

    def test_parse_stream(self):
        p = claude_cli.parse_stream(STREAM)
        self.assertEqual(p["search_queries"], ["Vienna coworking day pass"])
        self.assertEqual(p["search_result_urls"], ["https://a.example/x", "https://b.example/"])
        self.assertTrue(p["text"].startswith("Try"))
        self.assertFalse(p["is_error"])
        u = claude_cli.usage_from_result(p["result"])
        self.assertEqual(u, {"input_tokens": 120, "output_tokens": 50, "cost_usd": 0.03})

    def test_engine_with_fake_runner_logs_and_retries(self):
        os.environ["GEOLAB_NO_LIVE"] = "0"
        calls = []

        def runner(cmd, stdin, timeout, cwd=None, env=None):
            calls.append(stdin)
            self.assertNotIn("OPENAI_API_KEY", env or {})
            if len(calls) == 1:
                return {"rc": 1, "stdout": "", "stderr": "boom", "seconds": 0.1, "timeout": False}
            return {"rc": 0, "stdout": STREAM, "stderr": "", "seconds": 2.0, "timeout": False}
        try:
            res = get_engine("claude-cli", runner=runner).ask(P01, measurement_id="m-1", prompt_id="p01")
        finally:
            os.environ["GEOLAB_NO_LIVE"] = "1"
        self.assertEqual(calls, [P01, P01])  # verbatim prompt, one retry
        self.assertTrue(res["ok"])
        self.assertEqual(res["engine_meta"]["search_queries"], ["Vienna coworking day pass"])
        self.assertEqual(res["citations"][0]["url"], "https://a.example/x")
        self.assertEqual(res["model"], "claude-sonnet-x")
        runs = budget.read_runs()
        self.assertEqual([r["ok"] for r in runs], [False, True])
        self.assertEqual(runs[1]["measurement_id"], "m-1")
        self.assertEqual(runs[1]["cost_usd"], 0.03)

    def test_budget_cap_stops_before_call(self):
        os.environ["GEOLAB_NO_LIVE"] = "0"
        os.environ["GEOLAB_CALL_CAP"] = "0"

        def runner(*a, **k):
            raise AssertionError("must not run")
        try:
            with self.assertRaises(budget.BudgetExceeded):
                get_engine("claude-cli", runner=runner).ask(P01)
        finally:
            os.environ["GEOLAB_NO_LIVE"] = "1"


class TestGeminiAgy(B1Env):
    def test_cmd(self):
        self.assertEqual(gemini_agy.build_cmd(), ["agy-delegate", "--tier", "flash", "--read-only", "--allow-url",
                                                  "--timeout", "5m", "-"])

    def test_engine_with_fake_runner(self):
        os.environ["GEOLAB_NO_LIVE"] = "0"
        meta = {"status": "SUCCESS", "usage": {"input": 100, "output": 40, "thinking": 10}, "model": "Gemini X",
                "num_turns": 3, "duration_seconds": 12.5}

        def runner(cmd, stdin, timeout, cwd=None, env=None):
            self.assertIn("AGY_USAGE_LOG", env)
            return {"rc": 0, "stdout": "Use [Loftwerk](https://loftwerk.example/).\n",
                    "stderr": "AGY_USAGE " + json.dumps(meta) + "\n", "seconds": 13.0, "timeout": False}
        try:
            res = get_engine("gemini", runner=runner).ask(P01)
        finally:
            os.environ["GEOLAB_NO_LIVE"] = "1"
        self.assertTrue(res["ok"])
        self.assertEqual(res["model"], "Gemini X")
        self.assertEqual(res["usage"]["input_tokens"], 100)
        self.assertEqual(res["usage"]["output_tokens"], 50)
        self.assertEqual(res["engine_meta"]["num_turns"], 3)
        self.assertIs(res["engine_meta"]["web_search"], True)
        self.assertEqual(budget.calls_used(), 1)


class TestGeminiStreamMode(B1Env):
    def test_parse_real_stream_sample(self):
        from pathlib import Path
        txt = (Path(__file__).parent / "fixtures" / "agy_stream_sample.jsonl").read_text(encoding="utf-8")
        p = gemini_agy.parse_agy_stream(txt)
        self.assertEqual(p["status"], "SUCCESS")
        self.assertEqual(len(p["search_queries"]), 7)
        self.assertIn("search_web", p["tools_available"])
        self.assertTrue(p["text"])

    def test_stream_mode_engine(self):
        from pathlib import Path
        txt = (Path(__file__).parent / "fixtures" / "agy_stream_sample.jsonl").read_text(encoding="utf-8")
        os.environ["GEOLAB_NO_LIVE"] = "0"
        seen = {}

        def runner(cmd, stdin, timeout, cwd=None, env=None):
            seen["cmd"], seen["stdin"] = cmd, stdin
            return {"rc": 0, "stdout": txt, "stderr": "", "seconds": 30.0, "timeout": False}
        try:
            res = get_engine("gemini", mode="stream", runner=runner).ask("Cheapest place?")
        finally:
            os.environ["GEOLAB_NO_LIVE"] = "1"
        self.assertTrue(res["ok"])
        self.assertIs(res["engine_meta"]["web_search"], True)
        self.assertEqual(len(res["engine_meta"]["search_queries"]), 7)
        self.assertEqual(seen["cmd"][-1], "Cheapest place?")
        self.assertIsNone(seen["stdin"])
        self.assertIn("--settings", seen["cmd"])
        self.assertEqual(budget.calls_used(), 1)

    def test_stream_mode_gated(self):
        with self.assertRaises(LiveDisabled):
            get_engine("gemini", mode="stream").ask("x")


class FakeXai:
    def __init__(self):
        self.requests = []

    def __call__(self, req):
        self.requests.append(req)
        return {"model": "grok-4.7", "citations": ["https://a.example/1", "https://b.example/2"],
                "output": [{"type": "web_search_call", "action": {"query": "vienna coworking"}},
                           {"type": "message", "role": "assistant", "content": [
                               {"type": "output_text", "text": "Loftwerk is good.[[1]](https://a.example/1)",
                                "annotations": [{"type": "url_citation", "url": "https://a.example/1", "title": "1",
                                                 "start_index": 17, "end_index": 42}]}]}],
                "usage": {"input_tokens": 12, "output_tokens": 30}}


class TestXaiOpenAI(B1Env):
    def test_xai_request_shape(self):
        req = xai.build_responses_request("hi", allowed_domains=["a.example"],
                                          user_location={"country": "AT", "city": "Vienna"})
        self.assertEqual(req["url"], "https://api.x.ai/v1/responses")
        self.assertEqual(req["body"]["input"], [{"role": "user", "content": "hi"}])
        tool = req["body"]["tools"][0]
        self.assertEqual(tool["type"], "web_search")
        self.assertEqual(tool["filters"], {"allowed_domains": ["a.example"]})
        self.assertEqual(tool["user_location"]["type"], "approximate")
        self.assertEqual(req["headers"]["Authorization"], "Bearer <redacted>")
        with self.assertRaises(ValueError):
            xai.build_responses_request("hi", allowed_domains=["a"], excluded_domains=["b"])

    def test_xai_engine_with_mock_transport(self):
        t = FakeXai()
        res = get_engine("xai", transport=t).ask("Which coworking in Vienna?")
        self.assertTrue(res["ok"])
        self.assertEqual(res["citations"], [{"url": "https://a.example/1", "title": "1"}])
        self.assertEqual(res["engine_meta"]["search_queries"], ["vienna coworking"])
        self.assertEqual(res["engine_meta"]["all_sources"], ["https://a.example/1", "https://b.example/2"])
        self.assertEqual(t.requests[0]["body"]["input"][0]["content"], "Which coworking in Vienna?")
        self.assertNotIn("XAI_API_KEY", json.dumps(res))
        self.assertEqual(budget.calls_used(), 0)  # mock transport: not a model call

    def test_xai_transport_error_is_failed_answer(self):
        def bad(req):
            raise TimeoutError("slow")
        res = get_engine("xai", transport=bad).ask("x")
        self.assertFalse(res["ok"])
        self.assertIn("TimeoutError", res["error"])

    def test_grok_cli_cmd(self):
        cmd = xai.build_grok_cli_cmd("Which coworking?", cwd="/tmp/x")
        self.assertEqual(cmd[:3], ["grok", "-p", "Which coworking?"])
        for f in ("--verbatim", "--no-memory", "--no-subagents"):
            self.assertIn(f, cmd)

    def test_openai_builder_and_parser(self):
        req = openai_adapter.build_request("hi")
        self.assertEqual(req["body"]["tools"], [{"type": "web_search"}])
        self.assertEqual(req["headers"]["Authorization"], "Bearer <redacted>")
        resp = {"model": "gpt-5", "output": [
            {"type": "web_search_call", "action": {"type": "search", "query": "q1"}},
            {"type": "message", "content": [{"type": "output_text", "text": "See X.",
                                             "annotations": [{"type": "url_citation", "url": "https://x.example/",
                                                              "title": "X"}]}]}],
            "usage": {"input_tokens": 5, "output_tokens": 6}}
        res = get_engine("openai", transport=lambda r: resp).ask("hi")
        self.assertTrue(res["ok"])
        self.assertEqual(res["engine_meta"]["search_queries"], ["q1"])
        self.assertEqual(res["citations"][0]["url"], "https://x.example/")


class TestCitations(unittest.TestCase):
    def test_extract(self):
        c = extract_citations("See [A](https://a.example/x). Also https://b.example/y, and (https://c.example/z).")
        self.assertEqual([x["url"] for x in c], ["https://a.example/x", "https://b.example/y", "https://c.example/z"])
        self.assertEqual(c[0]["title"], "A")


if __name__ == "__main__":
    unittest.main()
