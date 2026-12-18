"""B5: the dashboard against a report the real pipeline produced (mock engine, no model calls).

The Antigravity tests render only a hand-written fixture. These tests run
`python3 -m geolab audit ... --mock` into a temp dir (GEOLAB_NO_LIVE=1) and check that
every section is filled with that report's own numbers, that each rate carries its n and
interval, that small slices are marked, and that the page stays safe with hostile strings.
"""

from __future__ import annotations

import copy
import glob
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from html.parser import HTMLParser
from pathlib import Path

from geolab import dashboard

GEO_LAB = Path(__file__).resolve().parent.parent
SMALL = 4


class _Sections(HTMLParser):
    """Text per section, text per table row per section, trace buttons, links, scripts."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.stack: list[str] = []
        self.text: dict[str, list[str]] = {}
        self.rows: dict[str, list[list[str]]] = {}
        self.in_row = False
        self.buttons: list[dict[str, str]] = []
        self.bad: list[tuple] = []
        self.scripts = 0
        self.report_json: list[str] = []
        self._in_json = False

    def handle_starttag(self, tag, attrs):
        d = {k: (v or "") for k, v in attrs}
        if tag == "section" and d.get("id"):
            self.stack.append(d["id"])
            self.text.setdefault(d["id"], [])
            self.rows.setdefault(d["id"], [])
        sec = self.stack[-1] if self.stack else ""
        if tag == "tr" and sec:
            self.rows[sec].append([])
            self.in_row = True
        if tag == "button" and "data-den-ids" in d:
            self.buttons.append({**d, "section": sec})
        if tag == "script":
            self.scripts += 1
            self._in_json = d.get("id") == "report-data"
        for k, v in attrs:
            if k.lower().startswith("on"):
                self.bad.append(("event-attr", tag, k))
            if k in ("href", "src") and not (v or "").startswith(("http://", "https://", "#")):
                self.bad.append(("url", tag, v))

    def handle_endtag(self, tag):
        if tag == "section" and self.stack:
            self.stack.pop()
        if tag == "tr":
            self.in_row = False
        if tag == "script":
            self._in_json = False

    def handle_data(self, data):
        if self._in_json:
            self.report_json.append(data)
        if self.stack:
            sec = self.stack[-1]
            self.text[sec].append(data)
            if self.in_row and self.rows[sec]:
                self.rows[sec][-1].append(data)

    def sec(self, sec_id: str) -> str:
        return re.sub(r"\s+", " ", " ".join(self.text.get(sec_id, [])))


def _parse(html_text: str) -> _Sections:
    p = _Sections()
    p.feed(html_text)
    p.close()
    return p


def _pct(v: float) -> str:
    return f"{v * 100:.1f}%"


def _ci(ci) -> str:
    return f"[{_pct(ci[0])}; {_pct(ci[1])}]"


class RealReportDashboardTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.tmp = tempfile.mkdtemp(prefix="b5-geolab-")
        env = dict(os.environ, GEOLAB_DATA=os.path.join(cls.tmp, "data"),
                   GEOLAB_RUNS=os.path.join(cls.tmp, "runs.jsonl"), GEOLAB_NO_LIVE="1")
        proc = subprocess.run(
            [sys.executable, "-m", "geolab", "audit", "https://hivedesk.example/day-pass", "--mock", "--budget", "60"],
            cwd=str(GEO_LAB), env=env, capture_output=True, text=True, timeout=300,
        )
        found = glob.glob(os.path.join(cls.tmp, "data", "measurements", "*", "report.json"))
        if proc.returncode != 0 or not found:
            raise RuntimeError(f"mock audit failed: rc={proc.returncode} {proc.stderr[-800:]}")
        cls.report = json.loads(Path(found[0]).read_text(encoding="utf-8"))
        cls.full = cls.report["full"]
        cls.metrics = cls.full["metrics"]
        cls.html = dashboard.render(cls.report)
        cls.p = _parse(cls.html)
        cls.answer_prompt = {a["answer_id"]: a["prompt_id"] for a in cls.full["answers"]}

    @classmethod
    def tearDownClass(cls) -> None:
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def _prompts(self, metric) -> int:
        return len({self.answer_prompt[a] for a in metric.get("den_ids") or [] if a in self.answer_prompt})

    def test_no_model_calls_were_logged_as_live(self):
        runs = Path(self.tmp) / "runs.jsonl"
        engines = {json.loads(l).get("engine") for l in runs.read_text().splitlines() if l.strip()} if runs.exists() else set()
        self.assertTrue(engines <= {"mock"}, engines)

    def test_all_sections_present_and_filled(self):
        for sec in ("sec-header", "sec-geohealth", "sec-scores", "sec-engines", "sec-intents", "sec-languages",
                    "sec-precision", "sec-competitors", "sec-comparison", "sec-accuracy", "sec-sources",
                    "sec-readiness", "sec-gaps", "sec-recommendations", "sec-experiments", "sec-answers"):
            with self.subTest(section=sec):
                self.assertIn(sec, self.p.text)
        for sec in ("sec-geohealth", "sec-scores", "sec-engines", "sec-intents", "sec-languages", "sec-precision",
                    "sec-competitors", "sec-sources", "sec-readiness", "sec-gaps", "sec-recommendations", "sec-answers"):
            with self.subTest(section=sec):
                self.assertNotIn("нет данных", self.p.sec(sec)[:400], f"{sec} renders as empty")

    def test_mention_rate_two_intervals_explained(self):
        mr = self.metrics["overall"]["mention_rate"]
        text = self.p.sec("sec-scores")
        self.assertIn(_pct(mr["value"]), text)
        self.assertIn(_ci(mr["ci95"]), text)
        self.assertIn(_ci(mr["ci95_runs"]), text)
        self.assertIn(f"k={mr['k']}, n={mr['n']}", text)  # k and n on the headline card
        self.assertIn("для вопросов такого рода", text)
        self.assertIn("если повторить те же вопросы", text)
        # each interval sits next to its own plain-language meaning
        self.assertIn(f"для вопросов такого рода вообще (другие формулировки дали бы другие ответы): {_ci(mr['ci95'])}", text)
        self.assertIn(f"если повторить те же вопросы в тех же движках (только случайность ответов): {_ci(mr['ci95_runs'])}", text)
        # real method codes get a Russian label, never only the raw code
        self.assertIn("Уилсон с t-квантилем", text) if mr["ci_method"] == "wilson_t_prompts" else None

    def test_sample_statement_shown(self):
        statement = self.full.get("sample_statement")
        self.assertIsInstance(statement, list, "report.full.sample_statement missing")
        self.assertTrue(statement)
        text = self.p.sec("sec-scores")
        for line in statement:
            with self.subTest(line=line[:40]):
                self.assertIn(re.sub(r"\s+", " ", line), text)

    def test_plan_stop_rule_shown(self):
        plan = self.full["plan"]
        text = self.p.sec("sec-precision")
        self.assertIn(re.sub(r"\s+", " ", plan["rule"]), text)
        stop_label = dashboard.STOP_REASON_LABELS.get(plan["stop_reason"], plan["stop_reason"])
        self.assertIn(f"Причина остановки {stop_label}", text)
        self.assertIn(f"{plan['calls_made']} / {plan['budget_calls']}", text)
        self.assertIn(f"±{plan['last_halfwidth'] * 100:.1f} п.п.", text)

    def test_by_language_rendered_with_n_and_interval(self):
        by_lang = self.metrics["by_language"]
        self.assertTrue(by_lang)
        rows = [" ".join(r) for r in self.p.rows["sec-languages"]][1:]
        self.assertEqual(len(rows), len(by_lang))
        for (lang, m), row in zip(sorted(by_lang.items()), rows):
            mr = m["mention_rate"]
            with self.subTest(lang=lang):
                self.assertIn(lang, row)
                self.assertIn(_pct(mr["value"]), row)
                self.assertIn(_ci(mr["ci95"]), row)
                self.assertIn(f"{mr['k']} из {mr['n']}", row)

    def test_small_slices_marked(self):
        checked = 0
        for group, sec in (("by_engine", "sec-engines"), ("by_intent", "sec-intents"), ("by_language", "sec-languages")):
            rows = [" ".join(r) for r in self.p.rows[sec]][1:]
            for (key, m), row in zip(sorted(self.metrics[group].items()), rows):
                n_prompts = self._prompts(m["mention_rate"])
                with self.subTest(group=group, key=key, prompts=n_prompts):
                    self.assertIn(f"промптов: {n_prompts}", row)
                    if n_prompts < SMALL:
                        self.assertIn("мало данных", row)
                    else:
                        self.assertNotIn("мало данных", row)
                    checked += 1
        self.assertGreater(checked, 0)
        # the mock world has 2 prompts per intent: at least one small row must exist
        self.assertTrue(any(self._prompts(m["mention_rate"]) < SMALL for m in self.metrics["by_intent"].values()))

    def test_every_rate_cell_has_n(self):
        for group, sec in (("by_engine", "sec-engines"), ("by_intent", "sec-intents"), ("by_language", "sec-languages")):
            rows = [" ".join(r) for r in self.p.rows[sec]][1:]
            for (key, m), row in zip(sorted(self.metrics[group].items()), rows):
                for name in ("mention_rate", "top3_rate", "citation_rate"):
                    metric = m.get(name) or {}
                    if metric.get("value") is not None:
                        with self.subTest(group=group, key=key, metric=name):
                            self.assertIn(f"{metric['k']} из {metric['n']}", row)
        comp_rows = " ".join(" ".join(r) for r in self.p.rows["sec-competitors"])
        for c in self.metrics["competitors"]:
            if isinstance(c.get("mention_rate"), dict) and c["mention_rate"].get("value") is not None:
                with self.subTest(competitor=c["name"]):
                    self.assertIn(f"{c['mention_rate']['k']} из {c['mention_rate']['n']}", comp_rows)

    def test_precision_table_is_a_budget_tradeoff(self):
        table = self.metrics["precision_table"]
        rows = [r for r in self.p.rows["sec-precision"] if r][1:len(table) + 1]
        self.assertEqual(len(rows), len(table))
        calls = [int(r[0]) for r in rows]
        self.assertEqual(calls, sorted(calls), "rows must be sorted by cost")
        header = " ".join(self.p.rows["sec-precision"][0])
        self.assertIn("Вызовов", header)
        self.assertIn("± для вопросов такого рода", header)
        self.assertIn("± если повторить те же вопросы", header)
        cheapest = min(table, key=lambda r: r["calls"])
        self.assertIn(f"±{cheapest['expected_halfwidth'] * 100:.1f} п.п.", " ".join(rows[0]))
        self.assertIn(f"±{cheapest['expected_halfwidth_runs'] * 100:.1f} п.п.", " ".join(rows[0]))
        self.assertIn("как в этом замере", self.p.sec("sec-precision"))
        self.assertTrue("Ни один вариант" in self.p.sec("sec-precision")
                        or "самый дешёвый с целевой точностью" in self.p.sec("sec-precision"))

    def test_traceability_on_real_report(self):
        ids = set(self.answer_prompt)
        by_metric = {b["data-metric"]: b for b in self.p.buttons}
        expected = []
        for name, m in self.metrics["overall"].items():
            expected.append((f"overall.{name}", m))
        for group in ("by_engine", "by_intent", "by_language"):
            for key, mm in self.metrics[group].items():
                for name, m in mm.items():
                    expected.append((f"{group}.{key}.{name}", m))
        n = 0
        for key, m in expected:
            if isinstance(m, dict) and m.get("den_ids"):
                with self.subTest(metric=key):
                    self.assertIn(key, by_metric)
                    self.assertEqual(by_metric[key]["data-den-ids"].split(","), m["den_ids"])
                    self.assertEqual([x for x in by_metric[key]["data-num-ids"].split(",") if x], m["num_ids"])
                    n += 1
        self.assertGreater(n, 10)
        for b in self.p.buttons:
            for aid in b["data-den-ids"].split(","):
                self.assertIn(aid, ids)

    def test_tables_list_every_source_and_readiness_check(self):
        src_rows = [" ".join(r) for r in self.p.rows["sec-sources"]][1:]
        self.assertEqual(len(src_rows), len(self.metrics["sources"]))
        n_ans = self.metrics.get("n_answers")
        for s, row in zip(self.metrics["sources"], src_rows):
            with self.subTest(domain=s["domain"]):
                self.assertIn(s["domain"], row)
                if n_ans:
                    self.assertIn(f"{s['count']} из {n_ans} ответов", row)
        chk_rows = [" ".join(r) for r in self.p.rows["sec-readiness"]][1:]
        self.assertEqual(len(chk_rows), len(self.full["readiness"]["checks"]))
        for c, row in zip(self.full["readiness"]["checks"], chk_rows):
            with self.subTest(check=c["id"]):
                self.assertIn(c["id"], row)
        # accuracy facts are empty in the mock world; the fixture has 7
        fixture = json.loads((GEO_LAB / "tests" / "fixtures" / "report_full_fixture.json").read_text(encoding="utf-8"))
        fp = _parse(dashboard.render(fixture))
        facts = fixture["full"]["metrics"]["accuracy"]["facts"]
        fact_rows = [" ".join(r) for r in fp.rows["sec-accuracy"]][1:]
        self.assertEqual(len(fact_rows), len(facts))
        for f, row in zip(facts, fact_rows):
            self.assertIn(f["text"][:30], row)

    def test_ci_method_codes_have_labels(self):
        codes = {m.get("ci_method") for m in self.metrics["overall"].values() if isinstance(m, dict)}
        for code in codes - {None}:
            with self.subTest(code=code):
                self.assertNotEqual(dashboard._method_label(code), code)
        self.assertIn("Один промпт", dashboard._method_label("normal_jeffreys_runs_single_prompt"))

    def test_hostile_strings_everywhere(self):
        payloads = ['<script>alert(1)</script>', '"><img src=x onerror=alert(2)>', "' onmouseover='x",
                    "</script><script>alert(3)</script>", "javascript:alert(4)", "  ", "<!--"]
        counter = [0]

        def walk(o, key=""):
            if isinstance(o, dict):
                return {k: walk(v, k) for k, v in o.items()}
            if isinstance(o, list):
                return [walk(v, key) for v in o]
            if isinstance(o, str):
                counter[0] += 1
                pay = payloads[counter[0] % len(payloads)]
                return pay if "url" in key else pay + o
            return o

        hostile = walk(copy.deepcopy(self.report))
        p = _parse(dashboard.render(hostile))
        self.assertEqual(p.bad, [])
        self.assertEqual(p.scripts, 2)
        self.assertEqual(json.loads("".join(p.report_json)), json.loads(json.dumps(dashboard.embedded_view(hostile))))

    def test_nan_does_not_break_embedded_json(self):
        broken = copy.deepcopy(self.report)
        broken["full"]["metrics"]["overall"]["mention_rate"]["value"] = float("nan")
        broken["full"]["metrics"]["overall"]["top3_rate"]["ci95"] = [float("-inf"), float("inf")]
        html_text = dashboard.render(broken)
        p = _parse(html_text)
        embedded = "".join(p.report_json)
        self.assertNotIn("NaN", embedded)
        self.assertNotIn("Infinity", embedded)
        json.loads(embedded, parse_constant=lambda c: self.fail(f"non-standard JSON constant {c}"))
        self.assertIn("не измерено", p.sec("sec-scores"))

    # ---- C5: research blocks on a pipeline-produced report (DECISIONS.md section B)

    def test_c5_headline_per_engine_and_intent(self):
        hl = self.metrics.get("headline") or {}
        self.assertTrue(hl.get("by_engine"), "metrics.headline missing in the pipeline report")
        text = self.p.sec("sec-headline")
        by_metric = {b["data-metric"]: b for b in self.p.buttons if b["section"] == "sec-headline"}
        for group in ("by_engine", "by_intent"):
            for key, ms in hl[group].items():
                for name in ("mention_rate", "first_place_rate"):
                    m = ms[name]
                    with self.subTest(group=group, key=key, metric=name):
                        self.assertEqual(by_metric[f"{group}.{key}.{name}"]["data-den-ids"].split(","), m["den_ids"])
                        self.assertIn(f"{m['k']} из {m['n']}", text)
                        self.assertIn(_ci(m["ci95"]), text)
                        self.assertIn(m["verdict_reason"], text)

    def test_c5_every_slice_verdict_visible(self):
        n = 0
        for group, sec in (("by_engine", "sec-engines"), ("by_intent", "sec-intents"), ("by_language", "sec-languages")):
            rows = [" ".join(r) for r in self.p.rows[sec]][1:]
            for (key, ms), row in zip(sorted(self.metrics[group].items()), rows):
                for name, m in ms.items():
                    if isinstance(m, dict) and m.get("verdict"):
                        with self.subTest(group=group, key=key, metric=name):
                            self.assertIn(dashboard.VERDICT_LABELS[m["verdict"]][0], row)
                            n += 1
        self.assertGreater(n, 10)
        self.assertIn(self.metrics["verdict_rule"]["text"], self.p.sec("sec-headline"))

    def test_c5_identity_and_hygiene_from_pipeline(self):
        ident = self.metrics.get("identity") or {}
        buttons = {b["data-metric"] for b in self.p.buttons}
        for e, mm in (ident.get("by_engine") or {}).items():
            for name, m in mm.items():
                if isinstance(m, dict) and m.get("den_ids"):
                    self.assertIn(f"identity.by_engine.{e}.{name}", buttons)
        text = self.p.sec("sec-hygiene")
        self.assertIn("CLI/API", text)
        for k, values in (self.metrics.get("measurement_labels") or {}).items():
            for v in values:
                with self.subTest(label=k, value=v):
                    self.assertIn(v, text)
        for pr in self.full["prompts"]:
            self.assertIn(pr["id"], text)
        gh = self.full.get("geohealth") or {}
        if gh.get("by_engine"):
            for e in gh["by_engine"]:
                self.assertIn(e, self.p.sec("sec-geohealth"))

    def test_c5_recommendations_and_experiments_from_pipeline(self):
        text = self.p.sec("sec-recommendations")
        for r in self.full["recommendations"]:
            with self.subTest(rec=r.get("id")):
                self.assertIn(dashboard.REC_KIND_LABELS[r["kind"]][0], text)
                for ev in r.get("evidence") or []:
                    if ev.get("evidence_level"):
                        self.assertIn(f"уровень доказательности: {dashboard.LEVEL_LABELS[ev['evidence_level']]}", text)
        self.assertNotIn("effect-size-flag", self.html)
        etext = self.p.sec("sec-experiments")
        for e in self.full["experiments"]:
            pw = e.get("power") or {}
            if pw.get("runs_needed_per_side") is not None:
                self.assertIn(f"нужно прогонов на сторону: {pw['runs_needed_per_side']}", etext)

    @unittest.skipUnless(shutil.which("node"), "node not installed: drawer JS not executed")
    def test_drawer_js_shows_exactly_den_ids(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "report.html"
            path.write_text(self.html, encoding="utf-8")
            out = subprocess.run(["node", str(GEO_LAB / "eval" / "b5" / "jscheck.js"), str(path)],
                                 capture_output=True, text=True, timeout=120)
        self.assertEqual(out.returncode, 0, out.stderr[-500:])
        m = re.search(r"buttons checked: (\d+), failures: (\d+), drawer hidden after Escape: (\w+)", out.stdout)
        self.assertIsNotNone(m, out.stdout)
        self.assertGreater(int(m.group(1)), 10)
        self.assertEqual(m.group(2), "0", out.stdout)
        self.assertEqual(m.group(3), "true")


if __name__ == "__main__":
    unittest.main()
