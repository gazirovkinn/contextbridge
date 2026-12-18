"""P3: README.md says no more than the code and the saved data show.

Every `python3 -m geolab <cmd> --flag` in the README exists in that command's parser; the numbers of the two cases
match the saved reports; the call counts match runs.jsonl; no booster, no GeoHealth as a result, no "first in Gemini".
No command is run except `-h`.
"""
from __future__ import annotations

import json
import re
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
README = (ROOT / "README.md").read_text(encoding="utf-8")
MEAS = ROOT / "data" / "measurements"


def _help(cmd: str) -> str:
    r = subprocess.run([sys.executable, "-m", "geolab", cmd, "-h"], cwd=ROOT, capture_output=True, text=True,
                       timeout=60, env={"GEOLAB_NO_LIVE": "1", "PATH": "/usr/bin:/bin"})
    return r.stdout + r.stderr


class ReadmeTests(unittest.TestCase):
    def test_short_and_clean(self):
        self.assertLessEqual(len(README.splitlines()), 150)
        self.assertNotRegex(README, re.compile(r"boost|буст", re.I))
        self.assertNotRegex(README, re.compile(r"перв\w* (?:место )?в Gemini|first in Gemini", re.I))
        for line in README.splitlines():
            if "GeoHealth" in line:
                self.assertIn("не результат", line)
        self.assertIn("11 из 14", README.split("\n## ")[0])  # the pitch number in the first section

    def test_no_builder_ids_or_status_paths(self):
        self.assertNotRegex(README, r"\b(?:[A-Z]\d{1,2}[ab]?|LEAD-[A-Z0-9]+)\b")
        self.assertNotIn("_status", README)
        self.assertIn("кодом выхода 6", README)
        self.assertIn("tests/test_e2_product.py", README)

    def test_every_command_and_flag_exists(self):
        cmds: dict[str, set[str]] = {}
        for line in README.splitlines():
            for m in re.finditer(r"python3 -m geolab ([a-z][a-z-]*)([^#\n]*)", line):
                cmds.setdefault(m.group(1), set()).update(re.findall(r"(--[a-z][a-z-]*)", m.group(2)))
        # continuation lines of `confirm`
        cmds.setdefault("confirm", set()).update(re.findall(r"(--[a-z][a-z-]*)", "--accept --reject"))
        self.assertGreaterEqual(len(cmds), 10)
        for cmd, flags in cmds.items():
            h = _help(cmd)
            self.assertIn(f"usage: geolab {cmd}", h, cmd)
            for fl in flags:
                self.assertIn(fl, h, (cmd, fl))
        mcp = subprocess.run([sys.executable, "mcp/server.py", "--help"], cwd=ROOT, capture_output=True, text=True, timeout=60)
        for fl in ("--http", "--public-url"):
            self.assertIn(fl, mcp.stdout)
        self.assertIn("GEOLAB_MCP_TOKEN", mcp.stdout)

    def test_case_numbers_match_saved_reports(self):
        s = json.loads((MEAS / "m-saii-at-20261212-200050" / "report.json").read_text(encoding="utf-8"))
        be = s["headline_v2"]["by_engine"]
        n = be["claude-cli"]["mention"]["n"] + be["gemini"]["mention"]["n"]
        self.assertIn(f"Мы {n} раз спросили", README)
        for e, word in (("claude-cli", "Claude называет SAII"), ("gemini", "Gemini называет")):
            m = be[e]["mention"]
            self.assertIn(f'{word} в {m["k"]} из {m["n"]}', README)
        r = be["gemini"]["recommendation"]
        self.assertIn(f'рекомендует в {r["k"]} из {r["n"]}', README)
        f = s["headline_v2"]["identity_fusion"]["gemini"]
        self.assertIn(f'в {f["k"]} из {f["n"]} ответов, где SAII назван', README)
        self.assertIn(f'{s["full"]["review_queue"]["open"]} фактов ждут', README)

        lo = json.loads((MEAS / "m-loffice-at-20261213-140015" / "report.json").read_text(encoding="utf-8"))
        fo = lo["full"]["metrics"]["verifiable"]["funnel"]["overall"] if lo["full"]["metrics"].get("verifiable") else lo["full"]["funnel"]["overall"]
        self.assertIn(f'запланировано {fo["planned"]} = получено {fo["received"]} + потеряно при сбое {fo["lost_in_incident"]}', README)
        self.assertIn(f'получено {fo["received"]} = с ответом {fo["answered"]} + ошибки сбора {fo["collection_error"]} + '
                      f'не завершено {fo["not_finished"]}', README)
        self.assertIn(f'{fo["names_offer_or_confirmed_alternative"]} ответа называют', README)
        self.assertIn(f'{lo["full"]["review_queue"]["open"]} спорных факта', README)
        lb = lo["headline_v2"]["by_engine"]
        self.assertIn(f'Claude называет предложение в {lb["claude-cli"]["mention"]["k"]} из {lb["claude-cli"]["mention"]["n"]}', README)
        self.assertIn(f'Gemini в {lb["gemini"]["mention"]["k"]} из {lb["gemini"]["mention"]["n"]}', README)

    @unittest.skipUnless((ROOT / "runs.jsonl").exists(), "public repo: the model-call log runs.jsonl is not published")
    def test_cost_lines_match_runs_jsonl(self):
        rows = [json.loads(x) for x in (ROOT / "runs.jsonl").read_text(encoding="utf-8").splitlines() if x.strip()]
        self.assertIn(f"{len(rows)} строк", README)

        def eng(mid, e):
            return sum(1 for r in rows if r.get("measurement_id") == mid and r.get("engine") == e and r.get("purpose") == "engine")
        sa, sg = eng("m-saii-at-20261212-200050", "claude-cli"), eng("m-saii-at-20261212-200050", "gemini")
        la, lg = eng("m-loffice-at-20261213-140015", "claude-cli"), eng("m-loffice-at-20261213-140015", "gemini")
        self.assertIn(f"{sa + sg} вызова движков (Claude {sa}, Gemini {sg})", README)
        self.assertIn(f"{la + lg} вызовов движков (Claude {la}, Gemini {lg})", README)


if __name__ == "__main__":
    unittest.main()
