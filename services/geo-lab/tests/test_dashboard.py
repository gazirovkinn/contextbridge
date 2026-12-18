"""Tests for geolab.dashboard (standard library unittest only)."""

from __future__ import annotations

import copy
import json
import re
import tempfile
import unittest
from html.parser import HTMLParser
from pathlib import Path
from typing import Any

from geolab import dashboard

FIXTURE_PATH = Path(__file__).resolve().parent / "fixtures" / "report_full_fixture.json"

REQUIRED_SECTION_IDS = (
    "sec-header",
    "sec-geohealth",
    "sec-scores",
    "sec-engines",
    "sec-intents",
    "sec-languages",
    "sec-precision",
    "sec-competitors",
    "sec-comparison",
    "sec-accuracy",
    "sec-sources",
    "sec-readiness",
    "sec-gaps",
    "sec-recommendations",
    "sec-experiments",
    "sec-answers",
)


class _DashboardInspector(HTMLParser):
    """Lightweight HTMLParser to inspect structure, links, scripts, and traceability."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.section_ids: list[str] = []
        self.all_ids: set[str] = set()
        self._section_stack: list[str] = []
        self.trace_elements: list[dict[str, Any]] = []
        self.anchor_links: list[dict[str, Any]] = []
        self.bad_external: list[tuple[str, str, str]] = []
        self.report_data_scripts: list[str] = []
        self._in_report_data = False
        self._report_data_buf: list[str] = []
        self.style_blocks: list[str] = []
        self._in_style = False
        self._style_buf: list[str] = []
        self.script_starts = 0
        self.script_ends = 0
        self.script_depth = 0
        self.min_script_depth = 0
        self.max_script_depth = 0
        self._in_exp_tbody = False
        self.experiments_tbody_rows = 0
        self._in_rec_article = False
        self.rec_article_links: list[list[dict[str, str]]] = []
        self.section_text: dict[str, list[str]] = {}
        self.competitor_row_classes: list[str] = []

    @property
    def current_section(self) -> str:
        return self._section_stack[-1] if self._section_stack else ""

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attr_map = {k: (v or "") for k, v in attrs}
        el_id = attr_map.get("id", "")
        if el_id:
            self.all_ids.add(el_id)

        if tag == "section" and el_id:
            self.section_ids.append(el_id)
            self._section_stack.append(el_id)
            self.section_text.setdefault(el_id, [])

        src = attr_map.get("src", "").strip()
        if src and re.match(r"^(https?:)?//", src, re.IGNORECASE):
            self.bad_external.append((tag, "src", src))

        if tag == "link":
            href = attr_map.get("href", "").strip()
            if href and re.match(r"^(https?:)?//", href, re.IGNORECASE):
                self.bad_external.append((tag, "href", href))

        if tag == "a":
            href = attr_map.get("href", "").strip()
            rel = attr_map.get("rel", "").strip()
            link_info = {"section": self.current_section, "href": href, "rel": rel}
            self.anchor_links.append(link_info)
            if self._in_rec_article and self.rec_article_links:
                self.rec_article_links[-1].append({"href": href, "rel": rel})

        if "data-den-ids" in attr_map:
            den_ids = [x for x in attr_map.get("data-den-ids", "").split(",") if x]
            num_ids = [x for x in attr_map.get("data-num-ids", "").split(",") if x]
            self.trace_elements.append(
                {
                    "tag": tag,
                    "section": self.current_section,
                    "metric": attr_map.get("data-metric", ""),
                    "num_ids": num_ids,
                    "den_ids": den_ids,
                }
            )

        if tag == "script":
            self.script_starts += 1
            self.script_depth += 1
            if self.script_depth > self.max_script_depth:
                self.max_script_depth = self.script_depth
            if attr_map.get("id") == "report-data" and attr_map.get("type") == "application/json":
                self._in_report_data = True
                self._report_data_buf = []

        if tag == "style":
            self._in_style = True
            self._style_buf = []

        if self.current_section == "sec-experiments":
            if tag == "tbody":
                self._in_exp_tbody = True
            elif tag == "tr" and self._in_exp_tbody:
                self.experiments_tbody_rows += 1

        if self.current_section == "sec-recommendations" and tag == "article":
            self._in_rec_article = True
            self.rec_article_links.append([])

        if self.current_section == "sec-competitors" and tag == "tr":
            self.competitor_row_classes.append(attr_map.get("class", ""))

    def handle_endtag(self, tag: str) -> None:
        if tag == "section" and self._section_stack:
            self._section_stack.pop()
        if tag == "script":
            self.script_ends += 1
            self.script_depth -= 1
            if self.script_depth < self.min_script_depth:
                self.min_script_depth = self.script_depth
            if self._in_report_data:
                self.report_data_scripts.append("".join(self._report_data_buf))
                self._in_report_data = False
                self._report_data_buf = []
        if tag == "style" and self._in_style:
            self.style_blocks.append("".join(self._style_buf))
            self._in_style = False
            self._style_buf = []
        if tag == "tbody" and self._in_exp_tbody:
            self._in_exp_tbody = False
        if tag == "article" and self._in_rec_article:
            self._in_rec_article = False

    def handle_data(self, data: str) -> None:
        if self._in_report_data:
            self._report_data_buf.append(data)
        if self._in_style:
            self._style_buf.append(data)
        if self.current_section:
            self.section_text.setdefault(self.current_section, []).append(data)


def _inspect(html_text: str) -> _DashboardInspector:
    parser = _DashboardInspector()
    parser.feed(html_text)
    parser.close()
    return parser


class DashboardTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.fixture: dict[str, Any] = json.loads(FIXTURE_PATH.read_text(encoding="utf-8"))
        cls.rendered: str = dashboard.render(cls.fixture)
        cls.inspector: _DashboardInspector = _inspect(cls.rendered)

    def test_all_section_ids_present(self) -> None:
        for sec_id in REQUIRED_SECTION_IDS:
            with self.subTest(section=sec_id):
                self.assertIn(sec_id, self.inspector.section_ids)

    def test_headline_numbers_formatted(self) -> None:
        scores_text = " ".join(self.inspector.section_text["sec-scores"])
        self.assertIn("50.0%", scores_text)
        self.assertIn("[15.0%; 85.0%]", scores_text)
        self.assertIn("43.8%", scores_text)
        self.assertIn("[11.9%; 81.5%]", scores_text)
        self.assertIn("2.1", scores_text)
        self.assertIn("[1.4; 2.9]", scores_text)
        self.assertIn("20.0%", scores_text)
        self.assertIn("[9.5%; 36.0%]", scores_text)
        self.assertIn("0.50", scores_text)
        self.assertIn("[0.33; 0.67]", scores_text)
        self.assertIn("31.2%", scores_text)
        self.assertIn("[6.8%; 72.8%]", scores_text)

        gh_text = " ".join(self.inspector.section_text["sec-geohealth"])
        self.assertIn("57.6", gh_text)
        self.assertIn("[41.2; 72.4]", gh_text)

        header_text = " ".join(self.inspector.section_text["sec-header"])
        self.assertIn("Kestrel Space", header_text)
        # D5: caveats moved out of the first screen into their own section after the method (finding 9)
        self.assertNotIn("fixture data, not a measurement", header_text)
        self.assertIn("fixture data, not a measurement", " ".join(self.inspector.section_text["sec-caveats"]))

    def test_every_metric_with_den_ids_has_clickable_element(self) -> None:
        by_metric = {el["metric"]: el for el in self.inspector.trace_elements if el["metric"]}
        metrics = self.fixture["full"]["metrics"]

        for key, m in metrics["overall"].items():
            if m.get("den_ids"):
                mkey = f"overall.{key}"
                with self.subTest(metric=mkey):
                    self.assertIn(mkey, by_metric)
                    self.assertEqual(by_metric[mkey]["tag"], "button")
                    self.assertEqual(by_metric[mkey]["den_ids"], m["den_ids"])
                    self.assertEqual(by_metric[mkey]["num_ids"], m["num_ids"])

        for eng, eng_metrics in metrics["by_engine"].items():
            for key, m in eng_metrics.items():
                if m.get("den_ids"):
                    mkey = f"by_engine.{eng}.{key}"
                    with self.subTest(metric=mkey):
                        self.assertIn(mkey, by_metric)
                        self.assertEqual(by_metric[mkey]["tag"], "button")
                        self.assertEqual(by_metric[mkey]["den_ids"], m["den_ids"])
                        self.assertEqual(by_metric[mkey]["num_ids"], m["num_ids"])

        for iid, intent_metrics in metrics["by_intent"].items():
            for key, m in intent_metrics.items():
                if m.get("den_ids"):
                    mkey = f"by_intent.{iid}.{key}"
                    with self.subTest(metric=mkey):
                        self.assertIn(mkey, by_metric)
                        self.assertEqual(by_metric[mkey]["tag"], "button")
                        self.assertEqual(by_metric[mkey]["den_ids"], m["den_ids"])
                        self.assertEqual(by_metric[mkey]["num_ids"], m["num_ids"])

    def test_embedded_json_roundtrips(self) -> None:
        self.assertEqual(len(self.inspector.report_data_scripts), 1)
        parsed = json.loads(self.inspector.report_data_scripts[0])
        self.assertEqual(parsed, json.loads(json.dumps(dashboard.embedded_view(self.fixture))))
        # every answer text is embedded exactly once and nothing of it is lost
        self.assertEqual([a["raw_text"] for a in parsed["full"]["answers"]],
                         [a["raw_text"] for a in self.fixture["full"]["answers"]])

    def test_no_external_resources_and_safe_links(self) -> None:
        self.assertEqual(self.inspector.bad_external, [])
        for css in self.inspector.style_blocks:
            self.assertNotRegex(css, r"url\(\s*['\"]?(https?:)?//", "External URL in CSS")
            self.assertNotIn("@import", css)

        external_anchors = [
            a
            for a in self.inspector.anchor_links
            if re.match(r"^(https?:)?//", a["href"], re.IGNORECASE)
        ]
        self.assertGreater(len(external_anchors), 0)
        for anchor in external_anchors:
            rel_tokens = set(anchor["rel"].split())
            with self.subTest(href=anchor["href"]):
                self.assertIn("noopener", rel_tokens)
                self.assertIn("noreferrer", rel_tokens)

    def test_script_injection_escaped_and_balanced_scripts(self) -> None:
        raw_texts = [a["raw_text"] for a in self.fixture["full"]["answers"]]
        self.assertTrue(any("<script>alert(1)</script>" in t for t in raw_texts))
        self.assertTrue(any("</script>" in t for t in raw_texts))

        self.assertNotIn("<script>alert(1)</script>", self.rendered)
        # D5: raw texts are embedded once (JSON, "<" as \u003c) and filled in by id; never as live HTML
        self.assertIn("\\u003cscript>alert(1)", self.rendered)
        self.assertNotIn("</", self.inspector.report_data_scripts[0])

        self.assertEqual(self.inspector.script_starts, 2)
        self.assertEqual(self.inspector.script_ends, 2)
        self.assertEqual(self.inspector.script_depth, 0)
        self.assertEqual(self.inspector.min_script_depth, 0)
        self.assertEqual(self.inspector.max_script_depth, 1)

    def test_null_values_render_as_not_measured(self) -> None:
        mutated = copy.deepcopy(self.fixture)
        mutated["full"]["metrics"]["overall"]["mention_rate"] = {
            "value": None,
            "n": 0,
            "k": 0,
            "ci95": None,
            "ci_method": "none",
            "ci95_runs": None,
            "num_ids": [],
            "den_ids": [],
            "note": "",
        }
        mutated["full"]["geohealth"]["score"] = None
        mutated["full"]["geohealth"]["ci95"] = None
        mutated["full"]["readiness"]["score"] = None

        html_text = dashboard.render(mutated)
        insp = _inspect(html_text)
        scores_text = " ".join(insp.section_text["sec-scores"])
        self.assertIn("не измерено", scores_text)
        # B5 fix: a bare substring check matched the "0.0%" inside "20.0%" (share of voice);
        # a null must not become a standalone 0.0%.
        self.assertIsNone(re.search(r"(?<![\d.])0\.0%", scores_text))
        self.assertIn("не измерено", " ".join(insp.section_text["sec-geohealth"]))
        self.assertIn("не измерено", " ".join(insp.section_text["sec-readiness"]))
        self.assertIn("не измерено", " ".join(insp.section_text["sec-experiments"]))

    def test_empty_full_renders(self) -> None:
        minimal = copy.deepcopy(self.fixture)
        minimal["full"] = {}
        html_text = dashboard.render(minimal)
        insp = _inspect(html_text)
        for sec_id in REQUIRED_SECTION_IDS:
            self.assertIn(sec_id, insp.section_ids)
        self.assertIn("нет данных", html_text)
        self.assertIn("не измерено", html_text)
        self.assertEqual(json.loads(insp.report_data_scripts[0]), minimal)

    def test_contract_only_report_renders(self) -> None:
        contract_only = {k: v for k, v in self.fixture.items() if k != "full"}
        html_text = dashboard.render(contract_only)
        insp = _inspect(html_text)
        for sec_id in REQUIRED_SECTION_IDS:
            self.assertIn(sec_id, insp.section_ids)
        self.assertIn("Kestrel Space", " ".join(insp.section_text["sec-header"]))
        self.assertIn("50.0%", " ".join(insp.section_text["sec-scores"]))
        self.assertEqual(json.loads(insp.report_data_scripts[0]), contract_only)

    def test_partial_full_renders(self) -> None:
        partial = {
            "offer": self.fixture["offer"],
            "measured_at": self.fixture["measured_at"],
            "caveats": self.fixture["caveats"],
            "full": {
                "offer": self.fixture["full"]["offer"],
                "readiness": self.fixture["full"]["readiness"],
            },
        }
        html_text = dashboard.render(partial)
        insp = _inspect(html_text)
        for sec_id in REQUIRED_SECTION_IDS:
            self.assertIn(sec_id, insp.section_ids)
        self.assertIn("62.5%", " ".join(insp.section_text["sec-readiness"]))
        self.assertIn("нет данных", " ".join(insp.section_text["sec-answers"]))

    def test_deterministic_output(self) -> None:
        again = dashboard.render(self.fixture)
        self.assertEqual(self.rendered, again)

        reordered = copy.deepcopy(self.fixture)
        reordered["full"]["metrics"]["by_engine"] = dict(
            reversed(list(reordered["full"]["metrics"]["by_engine"].items()))
        )
        reordered["full"]["metrics"]["by_intent"] = dict(
            reversed(list(reordered["full"]["metrics"]["by_intent"].items()))
        )
        self.assertEqual(self.rendered, dashboard.render(reordered))

    def test_write_creates_file(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            out_path = Path(tmp) / "nested" / "report.html"
            returned = dashboard.write(self.fixture, out_path)
            self.assertEqual(returned, str(out_path))
            self.assertTrue(out_path.is_file())
            self.assertEqual(out_path.read_text(encoding="utf-8"), self.rendered)

    def test_every_recommendation_shows_evidence_link(self) -> None:
        recs = self.fixture["full"]["recommendations"]
        self.assertEqual(len(self.inspector.rec_article_links), len(recs))
        for idx, links in enumerate(self.inspector.rec_article_links):
            http_links = [
                lnk for lnk in links if re.match(r"^https?://", lnk["href"], re.IGNORECASE)
            ]
            with self.subTest(rec_index=idx):
                self.assertGreaterEqual(len(http_links), 1)
                for lnk in http_links:
                    rel_tokens = set(lnk["rel"].split())
                    self.assertIn("noopener", rel_tokens)
                    self.assertIn("noreferrer", rel_tokens)

    def test_every_gap_shows_evidence_urls(self) -> None:
        gap_links = {
            a["href"]: set(a["rel"].split())
            for a in self.inspector.anchor_links
            if a["section"] == "sec-gaps"
        }
        for gap in self.fixture["full"]["gaps"]:
            for url in gap["evidence_urls"]:
                with self.subTest(gap=gap["id"], url=url):
                    self.assertIn(url, gap_links)
                    self.assertIn("noopener", gap_links[url])
                    self.assertIn("noreferrer", gap_links[url])

    def test_experiments_table_one_row_per_experiment(self) -> None:
        expected = len(self.fixture["full"]["experiments"])
        self.assertEqual(expected, 5)
        self.assertEqual(self.inspector.experiments_tbody_rows, expected)

    def test_all_data_den_ids_exist_in_answers(self) -> None:
        valid_ids = {a["answer_id"] for a in self.fixture["full"]["answers"]}
        self.assertGreater(len(self.inspector.trace_elements), 0)
        for el in self.inspector.trace_elements:
            self.assertGreater(len(el["den_ids"]), 0)
            den_set = set(el["den_ids"])
            for aid in el["den_ids"]:
                self.assertIn(aid, valid_ids)
            for aid in el["num_ids"]:
                self.assertIn(aid, valid_ids)
                self.assertIn(aid, den_set)

    def test_fixture_contract_and_offer_highlight(self) -> None:
        full = self.fixture["full"]
        self.assertEqual(len(self.fixture["engines"]), 2)
        self.assertEqual(len(full["intents"]), 3)
        self.assertEqual(len(full["prompts"]), 6)
        families = [p["family"] for p in full["prompts"]]
        self.assertEqual(families.count("non_branded"), 4)
        self.assertEqual(families.count("comparison"), 1)
        self.assertEqual(families.count("brand_probe"), 1)
        self.assertEqual(len(full["answers"]), 16)
        self.assertTrue(all("parsed" in a for a in full["answers"]))
        comps = full["metrics"]["competitors"]
        self.assertEqual(len(comps), 6)  # C5: + one look-alike of the offer; D5: + one institution
        self.assertEqual(sum(1 for c in comps if c["type"] == "indirect"), 1)
        self.assertEqual(sum(1 for c in comps if c["type"] == "lookalike"), 1)
        self.assertEqual(len(full["gaps"]), 7)  # C5: + identity, reason, cited-URL check; D5: + own page
        recs = full["recommendations"]
        self.assertEqual(len(recs), 5)  # D5: + dont_first
        self.assertIn("dont", {r["kind"] for r in recs})
        self.assertIn("test", {r["kind"] for r in recs})
        self.assertEqual(len(full["readiness"]["checks"]), 5)
        self.assertEqual(len(full["experiments"]), 5)
        self.assertTrue(all(e["status"] == "planned" for e in full["experiments"]))
        self.assertGreater(len(full["metrics"]["precision_table"]), 0)
        self.assertIn("row-offer", self.inspector.competitor_row_classes)



def _pct(v: Any) -> str:
    return f"{float(v) * 100:.1f}%"


def _sec(insp: _DashboardInspector, sec: str) -> str:
    return re.sub(r"\s+", " ", " ".join(insp.section_text.get(sec, [])))


class ResearchBlockTests(unittest.TestCase):
    """C5: the blocks DECISIONS.md section B asks the dashboard to make visible (R1, R3, R4, R5, R6, R9)."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.fixture = json.loads(FIXTURE_PATH.read_text(encoding="utf-8"))
        cls.full = cls.fixture["full"]
        cls.m = cls.full["metrics"]
        cls.html = dashboard.render(cls.fixture)
        cls.insp = _inspect(cls.html)
        cls.by_metric = {el["metric"]: el for el in cls.insp.trace_elements if el["metric"]}

    def test_new_sections_present_and_in_nav(self) -> None:
        for sec in ("sec-hygiene", "sec-headline", "sec-identity", "sec-different"):
            with self.subTest(section=sec):
                self.assertIn(sec, self.insp.section_ids)
                self.assertIn(f'href="#{sec}"', self.html)

    def test_headline_per_engine_and_intent_with_interval_n_trace(self) -> None:
        text = _sec(self.insp, "sec-headline")
        for group in ("by_engine", "by_intent"):
            for key, ms in self.m["headline"][group].items():
                for name in ("mention_rate", "first_place_rate"):
                    metric = ms[name]
                    with self.subTest(group=group, key=key, metric=name):
                        self.assertIn(_pct(metric["value"]), text)
                        self.assertIn(f"[{_pct(metric['ci95'][0])}; {_pct(metric['ci95'][1])}]", text)
                        self.assertIn(f"{metric['k']} из {metric['n']}", text)
                        el = self.by_metric[f"{group}.{key}.{name}"]
                        self.assertEqual(el["den_ids"], metric["den_ids"])
                        self.assertEqual(el["num_ids"], metric["num_ids"])
                        self.assertIn(dashboard.VERDICT_LABELS[metric["verdict"]][0], text)
                        self.assertIn(metric["verdict_reason"], text)
        # the cross-engine number sits only under the breakdown, in the same section
        self.assertLess(text.index("По движкам"), text.index("Все движки вместе"))

    def test_first_place_rate_traceable_everywhere(self) -> None:
        for group in ("by_engine", "by_intent", "by_language"):
            for key, ms in self.m[group].items():
                with self.subTest(group=group, key=key):
                    el = self.by_metric[f"{group}.{key}.first_place_rate"]
                    self.assertEqual(el["den_ids"], ms["first_place_rate"]["den_ids"])
        self.assertEqual(self.by_metric["overall.first_place_rate"]["num_ids"], self.m["overall"]["first_place_rate"]["num_ids"])

    def test_not_enough_data_is_a_result_with_rule_one_click_away(self) -> None:
        verdicts = [ms[n]["verdict"] for g in ("by_engine", "by_intent") for ms in self.m[g].values()
                    for n in ("mention_rate", "first_place_rate")]
        self.assertIn("not_enough_data", verdicts)
        self.assertIn("недостаточно данных, выводов не делать", _sec(self.insp, "sec-headline"))
        self.assertIn('id="verdict-rule"', self.html)
        self.assertIn(self.m["verdict_rule"]["text"], _sec(self.insp, "sec-headline"))
        badges = re.findall(r'<a class="badge [^"]*verdict[^"]*" href="([^"]+)"', self.html)
        self.assertGreater(len(badges), 10)
        self.assertEqual(set(badges), {"#verdict-rule"})

    def test_engine_difference_rendered_with_verdict(self) -> None:
        text = _sec(self.insp, "sec-headline")
        d = self.m["engine_difference"][0]
        self.assertIn(f"{d['diff'] * 100:+.1f} п.п.", text)
        self.assertIn(f"({d['verdict']})", text)
        self.assertIn(d["verdict_reason"], text)

    def test_avg_position_is_descriptive_not_a_headline_card(self) -> None:
        cards = re.findall(r'<span class="kpi-label">([^<]+)</span>', self.html)
        self.assertNotIn("Средняя позиция (описательно)", cards)
        self.assertIn("Первое место", cards)
        text = _sec(self.insp, "sec-scores")
        self.assertIn("Средняя позиция (описательно):", text)
        self.assertIn(self.m["overall"]["avg_position"]["note"].strip()[:40], text)

    def test_geohealth_only_with_by_engine_and_convention_note(self) -> None:
        text = _sec(self.insp, "sec-geohealth")
        self.assertIn("Индекс — условность.", text)
        for eng, g in self.full["geohealth"]["by_engine"].items():
            with self.subTest(engine=eng):
                self.assertIn(eng, text)
                self.assertIn(f"{g['score']:.1f}", text)
        no_be = copy.deepcopy(self.fixture)
        del no_be["full"]["geohealth"]["by_engine"]
        t2 = _sec(_inspect(dashboard.render(no_be)), "sec-geohealth")
        self.assertNotIn("57.6", t2)
        self.assertIn("GeoHealth не показан", t2)

    def test_identity_story_numbers_and_trace(self) -> None:
        text = _sec(self.insp, "sec-identity")
        gi = self.m["identity"]["by_engine"]["gemini"]
        fus, lo = gi["identity_fusion_rate"], gi["lookalike_only_rate"]
        k = len(set(fus["num_ids"]) | set(lo["num_ids"]))
        n = len(set(lo["den_ids"]) | set(fus["den_ids"]))
        self.assertIn(f"gemini не отличает Kestrel Space от «Kestrel Spaces Riga» в {k} из {n} ответов", text)
        el = self.by_metric["identity.story.gemini"]
        self.assertEqual(sorted(el["num_ids"]), sorted(set(fus["num_ids"]) | set(lo["num_ids"])))
        for e, mm in self.m["identity"]["by_engine"].items():
            for name in ("identity_fusion_rate", "lookalike_only_rate"):
                with self.subTest(engine=e, metric=name):
                    self.assertEqual(self.by_metric[f"identity.by_engine.{e}.{name}"]["den_ids"], mm[name]["den_ids"])
        gap = next(g for g in self.full["gaps"] if g["kind"] == "identity")
        self.assertEqual(sorted(self.by_metric[f"identity.gap.{gap['id']}"]["den_ids"]), sorted(gap["answer_ids"]))
        links = {a["href"] for a in self.insp.anchor_links if a["section"] == "sec-identity"}
        self.assertIn(gap["identity"]["cited_urls"][0]["url"], links)

    def test_lookalike_marked_and_never_the_offer(self) -> None:
        self.assertIn("row-lookalike", self.insp.competitor_row_classes)
        self.assertEqual(self.insp.competitor_row_classes.count("row-offer"), 1)
        self.assertIn("Двойник: похожая организация, не предложение", _sec(self.insp, "sec-competitors"))
        hacked = copy.deepcopy(self.fixture)  # a look-alike carrying the offer's own name stays a look-alike
        hacked["full"]["metrics"]["competitors"][-1]["name"] = "Kestrel Space"
        insp = _inspect(dashboard.render(hacked))
        self.assertIn("row-lookalike", insp.competitor_row_classes)

    def test_hygiene_labels_prompt_set_waves_urls(self) -> None:
        text = _sec(self.insp, "sec-hygiene")
        self.assertIn("Это поверхности CLI/API, а не потребительские приложения.", text)
        for a in self.full["answers"]:
            self.assertIn(a["model"], text)
        for p in self.full["prompts"]:
            with self.subTest(prompt=p["id"]):
                self.assertIn(re.sub(r"\s+", " ", p["text"]), text)
        self.assertIn(f"{len(self.full['prompts'])} промптов", text)
        self.assertIn("paraphrase", text)
        self.assertIn("pilot", text)
        self.assertIn("Волны плана", text)
        self.assertIn("не открывается", text)
        self.assertIn("404", text)
        for s in self.full["sample_statement"]:
            self.assertIn(s, text)

    def test_reason_quotes_with_engine_and_answer(self) -> None:
        text = _sec(self.insp, "sec-gaps")
        g = next(g for g in self.full["gaps"] if g["kind"] == "reason")
        q = g["reasons"]["NordicDesk"][0]
        self.assertIn(f"«{q['quote']}»", text)
        self.assertIn(q["engine"], text)
        self.assertEqual(self.by_metric[f"answer.{q['answer_id']}"]["den_ids"], [q["answer_id"]])

    def test_recommendation_kind_words_engines_evidence_levels(self) -> None:
        text = _sec(self.insp, "sec-recommendations")
        for word in ("сделать", "направление для проверки", "не тратить время"):
            self.assertIn(word, text)
        self.assertIn("Не для:", text)
        self.assertIn("в источнике эффект наблюдался только у gemini", text)
        self.assertIn("уровень доказательности: низкий", text)
        self.assertIn("тип источника: эксперимент вендора", text)
        self.assertIsNone(dashboard._EFFECT_NUMBER.search(text.split("Чего ждать")[1][:200]))
        self.assertNotIn("effect-size-flag", self.html)
        promised = copy.deepcopy(self.fixture)
        promised["full"]["recommendations"][0]["expected_effect"] = "+40% к видимости"
        self.assertIn("effect-size-flag", dashboard.render(promised))

    def test_experiment_power_prompts_and_verdict(self) -> None:
        text = _sec(self.insp, "sec-experiments")
        self.assertIn("нужно прогонов на сторону: 354", text)
        self.assertIn("мощности не хватает", text)
        self.assertIn("опыт: p01, p03", text)
        self.assertIn("контроль: p02, p04", text)
        self.assertIn(self.full["measurement_id"], text)
        measured = copy.deepcopy(self.fixture)
        e = measured["full"]["experiments"][0]
        e.update({"status": "measured", "verdict": "noise", "verdict_reason": "интервал содержит 0",
                  "control_movement": {"text": "контроль: конкуренты +0.050"}})
        t2 = _sec(_inspect(dashboard.render(measured)), "sec-experiments")
        self.assertIn("шум (noise)", t2)
        self.assertIn("интервал содержит 0", t2)
        self.assertIn("контроль: конкуренты +0.050", t2)

    def test_differs_block_links_resolve(self) -> None:
        text = _sec(self.insp, "sec-different")
        self.assertIn("адаптер и фикстуры, без живых данных", text)
        block = self.html.split('id="sec-different"')[1].split("</section>")[0]
        hrefs = re.findall(r'href="#([^"]+)"', block)
        self.assertGreaterEqual(len(hrefs), 5)
        for h in hrefs:
            self.assertIn(f'id="{h}"', self.html)
        with_rec = copy.deepcopy(self.fixture)
        with_rec["full"]["reconcile"] = [{"tracker": "<b>x</b>", "mention_rate": 0.3}]
        h2 = dashboard.render(with_rec)
        self.assertIn('id="sec-reconcile"', h2)
        self.assertIn("&lt;b&gt;x&lt;/b&gt;", h2)

    def test_absent_research_keys_render_not_measured(self) -> None:
        bare = copy.deepcopy(self.fixture)
        m = bare["full"]["metrics"]
        for k in ("headline", "identity", "engine_difference", "verdict_rule", "measurement_labels"):
            m.pop(k, None)
        for g in ("overall", "by_engine", "by_intent", "by_language"):
            for ms in ([m[g]] if g == "overall" else list(m[g].values())):
                ms.pop("first_place_rate", None)
                for x in ms.values():
                    if isinstance(x, dict):
                        x.pop("verdict", None)
        bare["full"]["gaps"] = [g for g in bare["full"]["gaps"] if g["kind"] not in ("identity", "reason")]
        bare["full"]["metrics"]["competitors"] = [c for c in m["competitors"] if c.get("type") != "lookalike"]
        insp = _inspect(dashboard.render(bare))
        self.assertIn("не измерено", _sec(insp, "sec-identity"))
        self.assertIn("не измерено", _sec(insp, "sec-headline"))
        for empty in ({"full": {}}, {}, {"full": {"metrics": {"headline": "x", "identity": [1], "engine_difference": "x"}}}):
            dashboard.render(empty)

    def test_hostile_strings_in_research_fields(self) -> None:
        payload = '</script><script>alert(1)</script>"><img src=x onerror=alert(2)>'
        counter = [0]

        def walk(o, key=""):
            if isinstance(o, dict):
                return {k: walk(v, k) for k, v in o.items()}
            if isinstance(o, list):
                return [walk(v, key) for v in o]
            if isinstance(o, str):
                counter[0] += 1
                return ("javascript:alert(3)" if "url" in key else payload + o)
            return o

        hostile = walk(copy.deepcopy(self.fixture))
        out = dashboard.render(hostile)
        insp = _inspect(out)
        self.assertEqual(insp.script_starts, 2)
        self.assertNotIn("<img src=x", out)
        self.assertNotIn('href="javascript:', out.lower())
        self.assertEqual(json.loads(insp.report_data_scripts[0]), json.loads(json.dumps(dashboard.embedded_view(hostile))))


class D5ImprovementRoundTests(unittest.TestCase):
    """D5: report order (finding 9), headline v2 and engine x intent (findings 1, 2), Fedor's stage 6 (F7),
    mention roles and phrase spans, competitor-instead vs identity (finding 4), reliability, stage ideas 2, 4, 5."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.fixture = json.loads(FIXTURE_PATH.read_text(encoding="utf-8"))
        cls.full = cls.fixture["full"]
        cls.html = dashboard.render(cls.fixture)
        cls.insp = _inspect(cls.html)
        cls.buttons = {el["metric"]: el for el in cls.insp.trace_elements if el["metric"]}

    def test_section_order_results_first(self) -> None:
        ids = self.insp.section_ids
        # E4: the judge's pitch order (EXPERT_JUDGE 3): numbers, slot machine, fusion, own site, do-not list, then advice
        order = ["sec-header", "sec-headline", "sec-slot", "sec-identity", "sec-own-page", "sec-dont", "sec-recommendations",
                 "sec-rows", "sec-competitor-instead", "sec-competitors", "sec-scores", "sec-geohealth", "sec-gaps",
                 "sec-experiments", "sec-hygiene", "sec-funnel", "sec-gates", "sec-caveats", "sec-answers", "sec-different"]
        pos = [ids.index(x) for x in order]
        self.assertEqual(pos, sorted(pos), ids)
        self.assertEqual(ids[-1], "sec-different")
        self.assertLess(ids.index("sec-own-page"), ids.index("sec-recommendations"))
        # pooled number only after the breakdown inside the headline
        hl = _sec(self.insp, "sec-headline")
        self.assertLess(hl.index("Движок × намерение"), hl.index("Все движки вместе"))

    def test_headline_v2_fallback_from_metrics(self) -> None:
        hl = _sec(self.insp, "sec-headline")
        self.assertIn("собрано страницей", hl)
        for e, src in (("claude-cli", self.full["metrics"]["headline"]["by_engine"]["claude-cli"]["mention_rate"]),):
            self.assertIn(f"{e}: назван в {src['k']} из {src['n']} ответов", hl)
        rr = self.full["metrics"]["roles"]["by_engine"]["claude-cli"]["recommendation_rate"]
        self.assertIn(f"рекомендован в {rr['k']} из {rr['n']} ответов", hl)
        b = self.buttons["headline_v2.claude-cli.recommendation"]
        self.assertEqual(b["den_ids"], rr["den_ids"])
        self.assertEqual(b["num_ids"], rr["num_ids"])

    def test_headline_v2_from_report(self) -> None:
        rep = copy.deepcopy(self.fixture)
        rep["headline_v2"] = {"sentences": ["claude-cli: назван в 3 из 4, рекомендован в 1 из 4 <b>x</b>"],
                              "by_engine": {"claude-cli": {"mention": {"k": 3, "n": 4, "rate": 0.75, "ci95": [0.3, 0.95]},
                                                           "recommendation": {"k": 1, "n": 4, "rate": 0.25, "ci95": [0.05, 0.7]}}}}
        out = dashboard.render(rep)
        insp = _inspect(out)
        hl = _sec(insp, "sec-headline")
        self.assertIn("из report.headline_v2", hl)
        self.assertIn("claude-cli: назван в 3 из 4, рекомендован в 1 из 4 <b>x</b>", hl)
        self.assertNotIn("<b>x</b>", out)
        # the short form gets its ids from the metrics block of the same slice
        btn = {el["metric"]: el for el in insp.trace_elements}["headline_v2.claude-cli.recommendation"]
        self.assertEqual(btn["den_ids"], self.full["metrics"]["roles"]["by_engine"]["claude-cli"]["recommendation_rate"]["den_ids"])

    def test_engine_by_intent_cells_and_difference_wording(self) -> None:
        cells = self.full["metrics"]["engine_by_intent"]["cells"]
        n = 0
        for e, row in cells.items():
            for i, c in row.items():
                for mk in ("mention_rate", "recommendation_rate"):
                    b = self.buttons.get(f"engine_by_intent.{e}.{i}.{mk}")
                    self.assertIsNotNone(b, (e, i, mk))
                    self.assertEqual(b["den_ids"], c[mk]["den_ids"])
                    n += 1
        self.assertGreaterEqual(n, 8)
        hl = _sec(self.insp, "sec-headline")
        self.assertIn("не различимо, наименьшая различимая разница 62 п.п.", hl)  # built from mde when text is absent
        self.assertIn("различимо: gemini минус claude-cli -50 п.п.", hl)
        self.assertNotIn("шум", hl.split("Доля упоминаний и первое место")[0])

    def test_rows_funnel_stability_gates(self) -> None:
        rows = _sec(self.insp, "sec-rows")
        for r in self.full["rows"]:
            self.assertIn(r["label"], rows)
            self.assertIn(r["calc"], rows)
            b = self.buttons[f"rows.{r['row_id']}"]
            self.assertEqual(b["den_ids"], r["denominator_ids"])
            self.assertEqual(b["num_ids"], r["numerator_ids"])
            self.assertIn(f"{len(r['numerator_ids'])} из {len(r['denominator_ids'])}", rows)
        self.assertIn("Устойчивость (отдельно от базовых долей)", rows)
        fun = _sec(self.insp, "sec-funnel")
        for label in ("Запланировано", "Получено", "Нет AI-блока", "Ошибка сбора", "Ссылки не извлечены", "Не завершено",
                      "Покрытие разметки", "Нужен человек"):
            self.assertIn(label, fun)
        self.assertIn("33.3%", fun)
        gates = _sec(self.insp, "sec-gates")
        self.assertIn("подтверждено автоматически (тест)", gates)
        self.assertIn("подтверждено лидом для демо-прогона", gates)
        self.assertIn("ab12cd34ef56ab12", gates)
        self.assertIn("совпадает с версией плана", gates)
        self.assertIn("https://nordicdesk.example/day-pass", gates)
        self.assertIn("«Day pass 26 EUR»", gates)
        self.assertIn("отклонена", gates)  # E4: status in words, with the reason
        self.assertIn("причина отказа: institution, not a coworking", gates)
        self.assertIn("Kestrel Spaces Riga", gates)  # declared look-alikes listed apart from alternatives
        self.assertIn("нужен человек", gates)
        self.assertIn("фраза не найдена дословно в ответе", gates)

    def test_competitor_instead_identity_institutions_apart(self) -> None:
        ci = _sec(self.insp, "sec-competitor-instead")
        self.assertIn("победа конкурента, а не путаница", ci)
        self.assertIn("двойник (объявлен клиентом)", ci)
        self.assertIn("Tallinn University", ci)
        self.assertIn("не конкуренты клуба и не ранжируются", ci)
        self.assertIn("competitor_instead.overall", self.buttons)
        comp = _sec(self.insp, "sec-competitors")
        self.assertNotIn("Tallinn University", comp)
        ident = _sec(self.insp, "sec-identity")
        self.assertIn("https://kestrelspaces-riga.example/about", ident)
        self.assertIn("identity.fusion_sources.kestrelspaces-riga.example", self.buttons)

    def test_unreliable_badge_on_first_place_and_verdict_rule(self) -> None:
        self.assertIn("измерение ненадёжно", _sec(self.insp, "sec-headline"))
        self.assertIn("измерение ненадёжно", _sec(self.insp, "sec-scores"))
        bare = copy.deepcopy(self.fixture)
        bare["full"]["metrics"].pop("reliability")
        self.assertNotIn("измерение ненадёжно", dashboard.render(bare))

    def test_geohealth_diagnosis_with_excluded_parts(self) -> None:
        gh = _sec(self.insp, "sec-geohealth")
        self.assertIn("Панель диагноза", gh)
        self.assertIn("Сравнения", gh)
        self.assertIn("not_enough_data: 2 ответа", gh)
        self.assertNotIn("GeoHealth", _sec(self.insp, "sec-headline"))

    def test_dont_first_own_page_feasible(self) -> None:
        dont = _sec(self.insp, "sec-dont")
        self.assertIn("Не тратить время на llms.txt", dont)
        self.assertIn("OtterlyAI GEO experiment #1", dont)
        self.assertTrue(any(a["section"] == "sec-dont" and a["href"] == "https://otterly.example/llms-txt"
                            for a in self.insp.anchor_links))
        own = _sec(self.insp, "sec-own-page")
        self.assertIn("1 DEC · open day · Save my seat", own)
        p2 = self.full["facts"][2]["phrase"]
        self.assertIn(p2, own)  # the answer's phrase next to the page excerpt
        ex = _sec(self.insp, "sec-experiments")
        self.assertIn("реально до 2026-12-18", ex)
        self.assertIn("повтор A/A реален до хакатона", ex)
        self.assertIn("не успеть до 2026-12-18; ответ не раньше 2027-01-03", ex)

    def test_slot_machine_side_by_side(self) -> None:
        slot = _sec(self.insp, "sec-slot")
        self.assertIn("Повтор 1", slot)
        self.assertIn("Повтор 2", slot)
        self.assertIn("slot.mention", self.buttons)
        b = self.buttons["slot.mention"]
        self.assertEqual(len({a.split("-r")[0] for a in b["den_ids"]}), 1)  # one engine x prompt cell
        self.assertIn("Интервал Уилсона по повторам одного вопроса", slot)

    def test_answers_embedded_once(self) -> None:
        for a in self.full["answers"]:
            line = a["raw_text"].splitlines()[1] if len(a["raw_text"].splitlines()) > 1 else a["raw_text"][:40]
            self.assertLessEqual(self.html.count(json.dumps(line, ensure_ascii=False)[1:-1].replace("<", "\\u003c")), 1)
        self.assertIn('data-fill="raw"', self.html)
        emb = json.loads(self.insp.report_data_scripts[0])
        self.assertFalse(any("engine_meta" in a for a in emb["full"]["answers"]))
        self.assertNotIn("num_ids", json.dumps(emb["full"]["metrics"]))

    def test_absent_new_keys_render_not_measured(self) -> None:
        bare = copy.deepcopy(self.fixture)
        for k in ("rows", "facts", "review_queue", "alternatives", "confirmation", "plan_version", "approval", "facts_summary"):
            bare["full"].pop(k, None)
        for k in ("roles", "engine_by_intent", "competitor_instead", "institutions", "funnel", "stability", "reliability"):
            bare["full"]["metrics"].pop(k, None)
        insp = _inspect(dashboard.render(bare))
        for sec in ("sec-rows", "sec-competitor-instead", "sec-funnel", "sec-gates"):
            self.assertIn("не измерено", _sec(insp, sec), sec)
        self.assertIn("не измерено (в отчёте нет metrics.engine_by_intent)", _sec(insp, "sec-headline"))
        for junk in ({"full": {"rows": "x", "facts": {"facts": 3}, "alternatives": [1], "approval": "x", "review_queue": 5,
                               "metrics": {"engine_by_intent": {"cells": {"e": "x"}, "differences": [1]}, "roles": [],
                                           "funnel": "x", "competitor_instead": {"by_competitor": [1]}}}},
                     {"headline_v2": "x", "full": {"answers": [1, {"answer_id": "a"}]}}):
            dashboard.render(junk)

    def test_hostile_strings_in_new_blocks(self) -> None:
        payload = '</script><script>alert(1)</script>"><img src=x onerror=alert(2)>'

        def walk(o, key=""):
            if isinstance(o, dict):
                return {k: walk(v, k) for k, v in o.items()}
            if isinstance(o, list):
                return [walk(v, key) for v in o]
            if isinstance(o, str):
                return "javascript:alert(3)" if "url" in key else payload + o
            return o

        hostile = copy.deepcopy(self.fixture)
        for k in ("rows", "facts", "review_queue", "alternatives", "confirmation", "plan_version", "approval"):
            hostile["full"][k] = walk(hostile["full"][k])
        for k in ("engine_by_intent", "competitor_instead", "institutions", "funnel", "stability"):
            hostile["full"]["metrics"][k] = walk(hostile["full"]["metrics"][k])
        hostile["full"]["gaps"] = walk(hostile["full"]["gaps"])
        out = dashboard.render(hostile)
        insp = _inspect(out)
        self.assertEqual(insp.script_starts, 2)
        self.assertNotIn("<img src=x", out)
        self.assertNotIn('href="javascript:', out.lower())


if __name__ == "__main__":
    unittest.main()
