"""SEC / S-B2 leftovers (EXPERT_SECURITY finding 3): client-facing files (report.json, report.html) carry no
operator details: no home-directory paths, plugin or MCP lists, command lines, isolation blocks, raw engine error
texts, usage-limit or permission-error phrases. A failed answer is a category plus a neutral sentence; the raw
text exists only in operator_log.jsonl. failed_answers agrees with the main funnel; slice failures sit under
their slice.

Checks look for path forms and error phrases, never for a bare user name (it is also a common word)."""
import json
import os
import re
import shutil
import tempfile
import unittest
from pathlib import Path

from geolab import report as report_mod
from geolab.store import Store

ROOT = Path(__file__).resolve().parents[1]
SAII = ROOT / "data" / "measurements" / "m-saii-at-20261212-200050"

FORBIDDEN_TEXT = [
    ("home path", re.compile(r"(?<![\w.])(/Users/[^/\s\"']+/|/home/[^/\s\"']+/|/private/var/|/var/folders/|~/\.(claude|gemini|grok|codex)\b)")),
    ("usage limit phrase", re.compile(r"hit your|usage limit|out of usage|resets \d|5-hour limit|rate.?limit(ed)? reached", re.I)),
    ("permission error", re.compile(r"PERMISSION_DENIED|AGY_SIGNAL|agy-doctor")),
    ("command line", re.compile(r"--setting-sources|--dangerously|--yolo\b|--output-format|\bclaude -p\b|\bgemini -p\b")),
    ("plugin id", re.compile(r"@claude-plugins|superpowers@")),
    ("traceback", re.compile(r"Traceback \(most recent call last\)")),
]
FORBIDDEN_KEYS = {"isolation", "isolation_note", "cmd", "stderr_tail", "plugins", "mcp_servers", "slash_commands",
                  "error_raw", "settings_path"}


def walk_strings(obj, path="$"):
    if isinstance(obj, dict):
        for k, v in obj.items():
            yield f"{path}.{k}#key", str(k)
            yield from walk_strings(v, f"{path}.{k}")
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            yield from walk_strings(v, f"{path}[{i}]")
    elif isinstance(obj, str):
        yield path, obj


def leaks_json(obj) -> list:
    out = []
    for p, s in walk_strings(obj):
        if p.endswith("#key"):
            if s in FORBIDDEN_KEYS:
                out.append(("operator key", p))
            continue
        for label, rx in FORBIDDEN_TEXT:
            if rx.search(s):
                out.append((label, p))
    return out


def leaks_text(text: str) -> list:
    out = [(label, len(rx.findall(text))) for label, rx in FORBIDDEN_TEXT if rx.search(text)]
    for k in FORBIDDEN_KEYS:
        if re.search(r'"%s"\s*:' % re.escape(k), text):
            out.append(("operator key", k))
    return out


# ------------------------------------------------------------------------------ fixture measurement
QUOTA_TEXT = "You've hit your 5-hour limit · resets 12:20am (Europe/Vienna)"
PERM_TEXT = 'rc=15 AGY_SIGNAL {"status":"PERMISSION_DENIED"} see /Users/someone/.gemini/tmp/x.log, run agy-doctor'
META = {"web_search": True, "resolved_model": "m-1", "collector": "cli",
        "isolation": {"plugins": [{"name": "superpowers@claude-plugins", "path": "/Users/someone/.claude/plugins/x"}],
                      "mcp_servers": [{"name": "local"}]},
        "cmd": "claude -p --setting-sources '' --model sonnet", "stderr_tail": "warn /Users/someone/x"}


def make_fixture(root: Path) -> tuple:
    st = Store(root)
    mid = st.new_measurement("fixture-offer")
    st.write_json(mid, "offer", {"url": "https://example.org/", "name": "Example Club", "languages": ["en"]})
    st.write_json(mid, "prompts", {"prompts": [
        {"id": "p01", "text": "best club in town", "family": "non_branded"},
        {"id": "p02", "text": "club town", "family": "non_branded", "slice": "short_q"}]})
    st.write_json(mid, "plan", {"engines": ["claude-cli", "gemini"]})
    ok = {"answer_id": "a-claude-cli-p01-r1", "prompt_id": "p01", "engine": "claude-cli", "ok": True,
          "raw_text": "Try Example Club; write to info@example.org.", "engine_meta": dict(META)}
    # main-slice failure: the quota text came back as the answer text (old adapter behaviour)
    q = {"answer_id": "a-claude-cli-p01-r2", "prompt_id": "p01", "engine": "claude-cli", "ok": False,
         "raw_text": QUOTA_TEXT, "error": "rc=1 " + QUOTA_TEXT, "engine_meta": dict(META)}
    # slice failure: permission error, plus a no_retry note carrying the raw code
    g = {"answer_id": "a-gemini-p02-r1", "prompt_id": "p02", "engine": "gemini", "ok": False, "raw_text": "",
         "error": PERM_TEXT, "status": "collection_error", "wave": 3,
         "engine_meta": {**META, "no_retry": "tool refused (PERMISSION_DENIED)"}}
    st.save_answer(mid, ok)
    st.save_answer(mid, q)
    # an old answer file written before the operator split (as in the saved SAII measurement): raw on disk
    p = st.answer_path(mid, g["answer_id"])
    p.write_text(json.dumps(g), encoding="utf-8")
    return st, mid


class TestFixtureReport(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="sec-b2-"))
        self.st, self.mid = make_fixture(self.tmp)
        self.rep = report_mod.build_report(self.st, self.mid)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_report_json_has_no_operator_details(self):
        self.assertEqual(leaks_json(self.rep), [])

    def test_report_html_has_no_operator_details(self):
        from geolab import dashboard
        html = dashboard.render(self.rep)
        self.assertEqual(leaks_text(html), [])

    def test_failed_answer_is_category_and_sentence(self):
        fa = self.rep["full"]["failed_answers"]
        self.assertEqual([x["answer_id"] for x in fa], ["a-claude-cli-p01-r2"])   # main slice only
        self.assertEqual(fa[0]["category"], "not_received")   # P2: one neutral category in client files
        self.assertTrue(fa[0]["error"])
        by_slice = self.rep["full"].get("failed_answers_by_slice") or {}
        self.assertEqual([x["answer_id"] for x in by_slice.get("short_q", [])], ["a-gemini-p02-r1"])
        self.assertEqual(by_slice["short_q"][0]["category"], "not_received")

    def test_failed_answer_text_not_in_answers(self):
        for a in self.rep["full"]["answers"]:
            if not a.get("ok"):
                self.assertFalse(a.get("raw_text"), a.get("answer_id"))

    def test_collector_label_stays(self):
        a = next(a for a in self.rep["full"]["answers"] if a.get("ok"))
        self.assertEqual(a.get("engine"), "claude-cli")
        self.assertEqual((a.get("engine_meta") or {}).get("collector"), "cli")

    def test_raw_text_kept_for_operator(self):
        log = self.st.read_operator_log(self.mid)
        self.assertTrue(any(QUOTA_TEXT in json.dumps(r, ensure_ascii=False) for r in log))


@unittest.skipUnless((SAII / "report.json").is_file(), "saved SAII measurement not present")
class TestSavedSaiiReport(unittest.TestCase):
    def setUp(self):
        self.rep = json.loads((SAII / "report.json").read_text(encoding="utf-8"))

    def test_report_json_clean(self):
        leaks = leaks_json(self.rep)
        self.assertEqual(leaks, [], f"{len(leaks)} leaks, first: {leaks[:5]}")

    def test_report_html_clean(self):
        html = (SAII / "report.html").read_text(encoding="utf-8")
        self.assertEqual(leaks_text(html), [])

    def test_failed_answers_match_main_funnel(self):
        f = self.rep["full"]
        ov = (f.get("funnel") or {}).get("overall") or {}
        n_main = (ov.get("collection_error") or 0) + (ov.get("not_finished") or 0)
        self.assertEqual(len(f["failed_answers"]), n_main)

    def test_emails_are_not_operator_accounts(self):
        """Addresses in report.json may only be public addresses quoted from pages or answers; none may sit in
        an operator-side field (engine_meta, plan, jobs, cost, waves)."""
        rx = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")
        bad = [p for p, s in walk_strings(self.rep) if not p.endswith("#key") and rx.search(s)
               and re.search(r"engine_meta|\.plan\.|\.jobs|\.cost|\.waves|\.approval|\.confirmation", p)
               and "search_result_urls" not in p]
        self.assertEqual(bad, [])


if __name__ == "__main__":
    unittest.main()
