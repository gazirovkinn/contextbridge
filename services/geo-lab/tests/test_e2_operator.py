"""E2 (S-B2, EXPERT_SECURITY finding 3): operator details stay out of what store hands to reports."""
import contextlib
import io
import json
import os
import shutil
import tempfile
import unittest

from geolab.engines.base import make_result
from geolab.runner import build_queue, run_queue
from geolab.store import Store, public_view, split_operator, error_kind, ERROR_READER

SECRET_BITS = ("/Users/someone/", "superpowers@claude-plugins", "You've hit your usage limit", "--setting-sources",
               "agy-doctor")


class LeakyEngine:
    """Mock engine that returns what the real adapters return: an isolation block with local paths and
    plugin lists, a command line, and (for q2) a usage-limit error."""
    name = "leaky"

    def ask(self, prompt_text, **ctx):
        meta = {"web_search": True, "resolved_model": "sonnet-x",
                "isolation": {"tools": ["WebSearch"], "plugins": [{"name": "superpowers@claude-plugins",
                                                                   "path": "/Users/someone/.claude/plugins/x"}],
                              "mcp_servers": [{"name": "local", "status": "connected"}]},
                "cmd": "claude -p --setting-sources '' --model sonnet", "stderr_tail": "warn /Users/someone/x"}
        if ctx.get("prompt_id") == "q2":
            return make_result("claude-cli", "sonnet", prompt_text, "", ok=False,
                               error="rc=1 You've hit your usage limit · resets 7pm (Europe/Vienna)",
                               engine_meta=meta)
        if ctx.get("prompt_id") == "q3":
            return make_result("gemini", "g", prompt_text, "", ok=False, engine_meta=meta,
                               error='rc=15 AGY_SIGNAL {"status":"PERMISSION_DENIED"} run agy-doctor')
        return make_result("claude-cli", "sonnet", prompt_text, "Try Loffice Wien.", ok=True, engine_meta=meta)


class TestOperatorLog(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.store = Store(self.tmp)
        self.prompts = [{"id": f"q{i}", "text": f"question {i}"} for i in (1, 2, 3)]

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _run(self):
        mid = self.store.new_measurement("leak")
        items = build_queue([p["id"] for p in self.prompts], ["leaky"], 1)
        with contextlib.redirect_stderr(io.StringIO()):
            run_queue(self.store, mid, self.prompts, items, {}, {"leaky": LeakyEngine()})
        return mid

    def test_report_view_has_no_operator_details(self):
        mid = self._run()
        handed = json.dumps(list(self.store.iter_answers(mid)), ensure_ascii=False)
        for bit in SECRET_BITS:
            self.assertNotIn(bit, handed, bit)
        self.assertNotIn('"isolation"', handed)
        self.assertNotIn('"cmd"', handed)
        # the answer files on disk are clean too (written public)
        for p in (self.store.mdir(mid) / "answers").glob("*.json"):
            txt = p.read_text(encoding="utf-8")
            for bit in SECRET_BITS:
                self.assertNotIn(bit, txt, (p.name, bit))
        # what the reader keeps: status, category, reader sentence; labels still work
        a2 = self.store.read_answer(mid, "a-leaky-q2-r1")
        self.assertEqual(a2["status"], "collection_error")
        self.assertEqual(a2["error_kind"], "quota")
        self.assertEqual(a2["error"], ERROR_READER["quota"])
        self.assertEqual(self.store.read_answer(mid, "a-leaky-q3-r1")["error_kind"], "tool_refused")
        a1 = self.store.read_answer(mid, "a-leaky-q1-r1")
        self.assertEqual(a1["engine_meta"].get("resolved_model"), "sonnet-x")
        self.assertTrue(a1["engine_meta"].get("web_search"))

    def test_operator_log_keeps_everything_one_line_per_attempt(self):
        mid = self._run()
        log = self.store.read_operator_log(mid)
        self.assertEqual(sorted(r["attempt_id"] for r in log), ["a-leaky-q1-r1", "a-leaky-q2-r1", "a-leaky-q3-r1"])
        raw = json.dumps(log, ensure_ascii=False)
        self.assertIn("You've hit your usage limit", raw)
        self.assertIn("superpowers@claude-plugins", raw)
        self.assertEqual(oct(os.stat(self.store.mdir(mid) / "operator_log.jsonl").st_mode & 0o777), "0o600")

    def test_old_answer_files_are_stripped_on_read_not_rewritten(self):
        mid = self.store.new_measurement("old")
        old = {"answer_id": "a-old", "engine": "claude-cli", "ok": False, "error": "You've hit your usage limit",
               "engine_meta": {"isolation": {"plugins": ["x"]}, "cmd": "claude -p", "web_search": False}}
        p = self.store.answer_path(mid, "a-old")
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(old), encoding="utf-8")
        a = next(self.store.iter_answers(mid))
        self.assertNotIn("isolation", a["engine_meta"])
        self.assertNotIn("cmd", a["engine_meta"])
        self.assertEqual(a["error_kind"], "quota")
        self.assertIn("isolation", json.loads(p.read_text())["engine_meta"])  # file untouched
        self.assertIn("isolation", self.store.read_answer(mid, "a-old", raw=True)["engine_meta"])

    def test_split_is_idempotent_and_categories(self):
        pub, op = split_operator({"answer_id": "x", "error": "timeout after 240s", "engine_meta": {"cmd": "c"}})
        self.assertEqual(pub["error_kind"], "timeout")
        self.assertEqual(public_view(pub), pub)
        self.assertIsNone(split_operator(pub)[1])
        self.assertEqual(error_kind("rc=2 something odd"), "other")
        self.assertEqual(error_kind(""), "other")


if __name__ == "__main__":
    unittest.main()
