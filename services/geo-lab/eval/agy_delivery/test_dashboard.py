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
        self.assertIn("fixture data, not a measurement", header_text)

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
        self.assertEqual(parsed, self.fixture)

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
        self.assertIn("&lt;script&gt;alert(1)&lt;/script&gt;", self.rendered)
        self.assertIn("&lt;/script&gt;", self.rendered)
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
        self.assertNotIn("0.0%", scores_text)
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
        self.assertEqual(len(comps), 4)
        self.assertEqual(sum(1 for c in comps if c["type"] == "indirect"), 1)
        self.assertEqual(len(full["gaps"]), 3)
        recs = full["recommendations"]
        self.assertEqual(len(recs), 4)
        self.assertIn("dont", {r["kind"] for r in recs})
        self.assertIn("test", {r["kind"] for r in recs})
        self.assertEqual(len(full["readiness"]["checks"]), 5)
        self.assertEqual(len(full["experiments"]), 5)
        self.assertTrue(all(e["status"] == "planned" for e in full["experiments"]))
        self.assertGreater(len(full["metrics"]["precision_table"]), 0)
        self.assertIn("row-offer", self.inspector.competitor_row_classes)


if __name__ == "__main__":
    unittest.main()
