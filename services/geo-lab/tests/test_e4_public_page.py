"""E4: S-B2 on the page side (EXPERT_SECURITY finding 3) as regression tests.

q05 (evals/_scratch_sec/probes/q05_data_pii.py) found operator details in report.html: home paths, plugin records,
usage-limit messages. q03 (q03_dashboard_fuzz.py) poisons every string of a report in three modes and checks the
rendered page for live markup. Both probes are read-only; their checks are re-implemented here.
"""
from __future__ import annotations

import copy
import json
import re
import unittest
from pathlib import Path

from geolab import dashboard

ROOT = Path(__file__).resolve().parents[1]
FIXTURE = ROOT / "tests" / "fixtures" / "report_full_fixture.json"
SAII = ROOT / "data" / "measurements" / "m-saii-at-20261212-200050" / "report.json"

OPERATOR = "jdoe-operator"
HOME = f"/Users/{OPERATOR}"
SECRET_MAIL = "operator.private@example.org"
LIMIT_MSG = "You've hit your 5-hour limit · resets 12:20am (Europe/Vienna) · out of usage credits"
AGY_MSG = 'rc=15 run agy-doctor to verify it parses.\nAGY_SIGNAL {"status":"PERMISSION_DENIED"}'

Q05_PATTERNS = {
    "home path": re.compile(r"/Users/[^/\s\"'<]+"),
    "operator name": re.compile(re.escape(OPERATOR)),
    "usage-limit / account message": re.compile(r"hit your [\w -]*limit|usage limit|usage credits|resets? at|resets \d|"
                                                r"logged in as|signed in as|account e-?mail", re.I),
    "plugin / isolation record": re.compile(r"\"isolation\"|\"plugins\"|\"mcp_servers\"|\"slash_commands\"|plugin-[a-z]+@"),
    "agy service text": re.compile(r"AGY_SIGNAL|agy-doctor|PERMISSION_DENIED"),
    "operator e-mail": re.compile(re.escape(SECRET_MAIL)),
    "command line": re.compile(r"claude -p --model|--dangerously|--mcp-config"),
}


def seeded_report() -> dict:
    """The fixture with everything q05 found in the real report, planted in every place it could sit."""
    rep = json.loads(FIXTURE.read_text(encoding="utf-8"))
    iso = {"tools": ["Bash", "Read"], "mcp_servers": [{"name": "private-mcp", "path": f"{HOME}/.mcp/server.js"}],
           "slash_commands": ["/secret"], "skills": [f"{HOME}/.claude/skills/x"],
           "plugins": [{"name": "plugin-secret@market", "source": "market", "path": f"{HOME}/.claude/plugins/secret"}],
           "account": {"email": SECRET_MAIL}}
    answers = rep["full"]["answers"]
    for a in answers:
        a["engine_meta"] = {"web_search": True, "isolated": True, "isolation": copy.deepcopy(iso),
                            "cmd": ["claude", "-p", "--model", "sonnet", "--mcp-config", f"{HOME}/cfg.json"],
                            "cwd": f"{HOME}/work", "account_email": SECRET_MAIL}
    bad = answers[-1]
    bad.update({"ok": False, "status": "collection_error", "error": "rc=1 " + LIMIT_MSG, "raw_text": LIMIT_MSG})
    bad2 = answers[-2]
    bad2.update({"ok": False, "error": AGY_MSG, "raw_text": ""})
    rep["full"]["failed_answers"] = [{"answer_id": bad["answer_id"], "engine": bad["engine"], "error": "rc=1 " + LIMIT_MSG},
                                     {"answer_id": bad2["answer_id"], "engine": bad2["engine"], "error": AGY_MSG}]
    rep["engine_meta"] = {"isolation": copy.deepcopy(iso)}
    rep["full"]["run_log"] = {"cmd": f"python3 {HOME}/geo-lab/run.py", "note": f"stored at {HOME}/geo-lab/data"}
    rep["caveats"] = list(rep.get("caveats") or []) + [f"debug: {HOME}/Library/x.log"]
    return rep


def poison(o, mode, payload):
    if isinstance(o, str):
        return "javascript:alert(4)//" + o if mode == "url" else o + payload
    if isinstance(o, list):
        return [poison(x, mode, payload) for x in o]
    if isinstance(o, dict):
        return {(k + payload if mode == "keys" else k): poison(v, mode, payload) for k, v in o.items()}
    return o


P1 = "\"><img src=x onerror=alert(1)>'</script><script>alert(2)</script><!--"
P2 = " zz onmouseover=alert(3) "


def q03_violations(page: str) -> dict:
    """q03's audit: payloads alive outside the two script blocks, handlers outside quotes, javascript: links,
    '</script' inside the embedded JSON, and the embedded JSON must parse."""
    m = re.search(r'<script type="application/json" id="report-data">(.*?)</script>\s*<script>(.*?)</script>', page, re.S)
    emb = m.group(1) if m else ""
    outside = page.replace(m.group(0), "") if m else page
    raw = len(re.findall(r"<img src=x|<script>alert", outside))
    attr = 0
    for tag in re.findall(r"<[a-zA-Z][^<>]*>", outside):
        bare = re.sub(r"'[^']*'", "''", re.sub(r'"[^"]*"', '""', tag))
        if re.search(r"onmouseover|onerror", bare):
            attr += 1
    js = len(re.findall(r'(?:href|src)\s*=\s*["\']?\s*javascript:', outside, re.I))
    parses = bool(m) and isinstance(json.loads(emb), dict)
    return {"raw": raw, "attr": attr, "js_href": js, "script_in_json": emb.lower().count("</script"),
            "json_broken": 0 if parses else 1}


class PublicPageTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.rep = seeded_report()
        cls.page = dashboard.render(cls.rep)

    def test_seeded_operator_details_never_reach_the_page(self):
        counts = {k: len(rx.findall(self.page)) for k, rx in Q05_PATTERNS.items()}
        self.assertEqual(counts, {k: 0 for k in Q05_PATTERNS}, counts)

    def test_seed_is_real(self):
        raw = json.dumps(self.rep, ensure_ascii=False)
        for k in ("home path", "usage-limit / account message", "plugin / isolation record", "operator e-mail"):
            self.assertTrue(Q05_PATTERNS[k].search(raw), k)

    def test_embedded_answers_are_allow_listed(self):
        emb = dashboard.embedded_view(self.rep)
        for a in emb["full"]["answers"]:
            self.assertTrue(set(a) <= set(dashboard.ANSWER_ALLOW), set(a) - set(dashboard.ANSWER_ALLOW))
            self.assertNotIn("engine_meta", a)
            self.assertNotIn("error", a)
        self.assertNotIn("engine_meta", emb)
        self.assertNotIn("cmd", json.dumps(emb["full"].get("run_log")))

    def test_error_rows_show_category_and_sentence(self):
        emb = dashboard.embedded_view(self.rep)
        by = {a["answer_id"]: a for a in emb["full"]["answers"]}
        bad = by[self.rep["full"]["answers"][-1]["answer_id"]]
        self.assertEqual(bad["error_category"], "usage_limit")
        self.assertEqual(bad["raw_text"], "")
        self.assertIn("лимит", bad["error_text"])
        bad2 = by[self.rep["full"]["answers"][-2]["answer_id"]]
        self.assertEqual(bad2["error_category"], "permission")
        self.assertEqual([f["error_category"] for f in emb["full"]["failed_answers"]], ["usage_limit", "permission"])
        self.assertIn("error-row", self.page)
        self.assertIn("лимит исполнителя", self.page)

    def test_labels_kept_for_how_measured(self):
        emb = dashboard.embedded_view(self.rep)
        self.assertTrue(all(a.get("labels", {}).get("web_search") is True for a in emb["full"]["answers"]))

    def test_public_report_idempotent_and_leaves_input_alone(self):
        before = json.dumps(self.rep, sort_keys=True)
        once = dashboard.public_report(self.rep)
        self.assertEqual(once, dashboard.public_report(once))
        self.assertEqual(before, json.dumps(self.rep, sort_keys=True))

    def test_model_text_keeps_wording_but_loses_paths(self):
        rep = copy.deepcopy(self.rep)
        a = rep["full"]["answers"][0]
        a["raw_text"] = a["raw_text"] + f"\nDesk resets at 9am daily. Log: {HOME}/x.txt"
        emb = dashboard.embedded_view(rep)
        t = emb["full"]["answers"][0]["raw_text"]
        self.assertIn("resets at 9am", t)
        self.assertNotIn(OPERATOR, t)
        self.assertIn(dashboard.PATH_MASK, t)

    def test_q03_fuzz_modes_on_seeded_fixture(self):
        for mode in ("append", "url", "keys"):
            page = dashboard.render(poison(copy.deepcopy(self.rep), mode, P1 + P2))
            self.assertEqual(q03_violations(page), {"raw": 0, "attr": 0, "js_href": 0, "script_in_json": 0, "json_broken": 0},
                             mode)

    @unittest.skipUnless(SAII.exists(), "SAII measurement not on disk")
    def test_q03_fuzz_and_q05_on_real_saii_report(self):
        rep = json.loads(SAII.read_text(encoding="utf-8"))
        page = dashboard.render(rep)
        counts = {k: len(rx.findall(page)) for k, rx in Q05_PATTERNS.items()}
        self.assertEqual(counts, {k: 0 for k in Q05_PATTERNS}, counts)
        for mode in ("append", "url", "keys"):
            page = dashboard.render(poison(copy.deepcopy(rep), mode, P1 + P2))
            self.assertEqual(q03_violations(page), {"raw": 0, "attr": 0, "js_href": 0, "script_in_json": 0, "json_broken": 0},
                             mode)


if __name__ == "__main__":
    unittest.main()
