"""P3 (13.12): what the owner and the jury see first, on the two saved measurements and on small fixtures.

1. "not enough data" explains itself (why in numbers, what would be needed);
2. the review queue is shown as the step where a person confirms, and no queued fact is counted;
3. the click path shows the phrase exactly as it stands in the answer (phrase_raw / stored span);
4. the first screen: pitch sentence built from the data, no booster, no GeoHealth headline, no "first in Gemini";
5. nothing of the operator in the new blocks.
Pages are rendered in memory; nothing is written into the measurement folders.
"""
from __future__ import annotations

import copy
import json
import re
import unittest
from html.parser import HTMLParser
from pathlib import Path

from geolab import dashboard, stats

ROOT = Path(__file__).resolve().parents[1]
SAII = ROOT / "data" / "measurements" / "m-saii-at-20261212-200050" / "report.json"
LOFFICE = ROOT / "data" / "measurements" / "m-loffice-at-20261213-140015" / "report.json"

_CACHE: dict[str, tuple[dict, str]] = {}


def _load(path: Path) -> tuple[dict, str]:
    key = str(path)
    if key not in _CACHE:
        rep = json.loads(path.read_text(encoding="utf-8"))
        _CACHE[key] = (rep, dashboard.render(copy.deepcopy(rep)))
    rep, page = _CACHE[key]
    return copy.deepcopy(rep), page


class _Text(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.out: list[str] = []
        self.skip = 0

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style"):
            self.skip += 1
        if tag in ("p", "div", "li", "tr", "h1", "h2", "blockquote", "pre"):
            self.out.append("\n")
        if tag in ("td", "th"):
            self.out.append(" | ")

    def handle_endtag(self, tag):
        if tag in ("script", "style"):
            self.skip -= 1

    def handle_data(self, data):
        if not self.skip:
            self.out.append(data)


def text_of(html: str) -> str:
    t = _Text()
    t.feed(html)
    return re.sub(r"[ \t]+", " ", "".join(t.out))


def section(page: str, sid: str) -> str:
    m = re.search(r'<section id="%s".*?</section>' % re.escape(sid), page, re.S)
    return m.group(0) if m else ""


def block(page: str, bid: str) -> str:
    """A sub-block div by id, up to the next sibling sub-block of the same section."""
    i = page.find(f'id="{bid}"')
    if i < 0:
        return ""
    start = page.rfind("<div", 0, i)
    depth, pos = 0, start
    for m in re.finditer(r"<(/?)div\b", page[start:]):
        depth += -1 if m.group(1) else 1
        if depth == 0:
            pos = start + m.end()
            break
    return page[start:page.find(">", pos) + 1]


def visible(page: str) -> str:
    return text_of(re.sub(r'<script type="application/json".*?</script>', "", page, flags=re.S))


FORBIDDEN = re.compile(r"boost|буст|first in gemini|перв\w* (?:место )?в gemini|gemini[^.]{0,20}перв\w+ мест", re.I)


# --------------------------------------------------------------------------- 4. first screen
class FirstScreen(unittest.TestCase):
    def test_saii_pitch_sentence_and_one_number(self):
        rep, page = _load(SAII)
        lead = text_of(block(page, "lead"))
        self.assertIn("Мы 136 раз задали ИИ вопросы покупателя", lead)
        self.assertIn("примерно в одном ответе из пяти (27 из 136)", lead)
        self.assertIn("Gemini в 11 из 14 ответов, где «SAII» назван, смешивает его с другой организацией", lead)
        self.assertIn("AI Society Vienna", lead)
        big = re.search(r'<span class="lead-big">([^<]+)</span>', page).group(1)
        self.assertEqual(big, "11 из 14")
        # the lead sits in the header, above every result section
        self.assertLess(page.find('id="lead"'), page.find('<section id="sec-headline"'))

    def test_pitch_is_built_from_the_data(self):
        rep, _ = _load(SAII)
        rep["headline_v2"]["identity_fusion"]["gemini"].update({"k": 9, "n": 14})
        rep["headline_v2"]["by_engine"]["claude-cli"]["mention"].update({"k": 3, "n": 60})
        page = dashboard.render(rep)
        lead = text_of(block(page, "lead"))
        self.assertIn("Мы 131 раз задали", lead)
        self.assertIn("17 из 131", lead)
        self.assertIn("9 из 14", lead)
        self.assertNotIn("11 из 14", lead)
        self.assertNotIn("136", lead)

    def test_loffice_lead_says_too_early_and_links_why(self):
        _, page = _load(LOFFICE)
        lead = block(page, "lead")
        t = text_of(lead)
        self.assertIn("Мы 53 раза задали ИИ", t)
        self.assertIn("Claude 0 из 30, Gemini 7 из 23", t)
        self.assertIn("рекомендуют «LOFFICE» в 0 из 53", t)
        self.assertIn("Вывод делать рано", t)
        self.assertIn('href="#why-not-enough"', lead)

    def test_no_booster_no_first_in_gemini_on_either_page(self):
        for path in (SAII, LOFFICE):
            _, page = _load(path)
            vis = visible(page)
            self.assertIsNone(FORBIDDEN.search(vis), (path.parent.name, FORBIDDEN.search(vis)))
            # the only "Booster" in the files is a club format quoted inside one engine answer (embedded data, SAII
            # a-...: "R-Booster"); our own wording never has it
            own = re.sub(r'<script type="application/json".*?</script>', "", page, flags=re.S)
            self.assertNotRegex(own, re.compile(r"boost", re.I))
            rep, _ = _load(path)
            in_answers = sum(len(re.findall(r"(?i)boost", a.get("raw_text") or "")) for a in rep["full"]["answers"])
            self.assertEqual(len(re.findall(r"(?i)boost", page)), in_answers)

    def test_geohealth_only_as_labelled_diagnosis_lower_down(self):
        for path in (SAII, LOFFICE):
            _, page = _load(path)
            for sid in ("sec-header", "sec-headline", "sec-slot", "sec-identity"):
                self.assertNotIn("GeoHealth", section(page, sid), (path.parent.name, sid))
            gh = section(page, "sec-geohealth")
            if gh:
                self.assertIn("Не заголовок отчёта: соглашение", gh)

    def test_every_percentage_on_the_first_screen_has_k_of_n(self):
        for path in (SAII, LOFFICE):
            _, page = _load(path)
            hv2 = block(page, "headline-v2")
            sentences = "\n".join(text_of(x) for x in re.findall(r'<p class="hv2-sentence">.*?</p>', hv2, re.S))
            first = text_of(block(page, "lead")) + "\n" + sentences
            for cell in re.findall(r'<div class="hv2-cell">.*?</div></div>', hv2, re.S):  # number cell: k of n above the %
                if "%" in cell:
                    self.assertRegex(text_of(cell), r"\d+ из \d+")
            for sent in re.split(r"(?<=\.)\s+|\n", first):
                sent = re.sub(r"95% (?:ДИ|интервал)", "", sent)   # the interval's level is not a share
                if "п.п." in sent and "%" not in sent:
                    continue
                if "%" in sent and "Почему знаменатели" not in sent:
                    self.assertRegex(sent, r"\d+ из \d+", (path.parent.name, sent))

    def test_mention_never_worded_as_recommendation_in_lead(self):
        for path in (SAII, LOFFICE):
            _, page = _load(path)
            lead = text_of(block(page, "lead"))
            named = re.search(r"назвали ([^;.]+)", lead).group(1)
            self.assertNotIn("рекоменд", named)
            self.assertIn("Назван ещё не значит рекомендован", lead)


# --------------------------------------------------------------------------- 1. not enough data
class NotEnoughData(unittest.TestCase):
    def test_loffice_block_explains_in_numbers(self):
        rep, page = _load(LOFFICE)
        b = block(page, "why-not-enough")
        self.assertTrue(b)
        t = text_of(b)
        self.assertIn("Почему «недостаточно данных» и сколько ответов нужно", t)
        self.assertIn("Ответов пока слишком мало, чтобы делать вывод", t)  # one sentence first
        v = rep["full"]["metrics"]["verifiable"]["headline"]
        for e, word in (("claude-cli", "Claude"), ("gemini", "Gemini")):
            for key, w in (("named", "назван"), ("recommended", "рекомендован")):
                m = v[e][key]
                hw = (m["ci95"][1] - m["ci95"][0]) / 2
                row = re.search(re.escape(f"{word}: {w}") + r"[^\n]*", t).group(0)
                self.assertIn(f'{m["k"]} из {m["n"]}', row)
                self.assertIn(f'| {m["n_prompts"]} |', row)
                self.assertIn(("±" + f"{hw * 100:.1f}".replace(".", ",") + " п.п. при пороге"), row)
                self.assertRegex(row, r"около \d+ вопрос\w* по \d+ повтор\w*, это \d+ ответ")

    def test_sizing_matches_the_report_interval_method(self):
        rep, page = _load(LOFFICE)
        t = text_of(block(page, "why-not-enough"))
        m = rep["full"]["metrics"]["verifiable"]["headline"]["claude-cli"]["named"]
        amap = {a["answer_id"]: a for a in rep["full"]["answers"]}
        cells = dashboard._cells_for(m, amap, "claude-cli")
        lo, hi, _ = stats.prompt_interval(cells, method="wilson_t_prompts")
        self.assertAlmostEqual(lo, m["ci95"][0], places=3)   # same method as the number itself
        self.assertAlmostEqual(hi, m["ci95"][1], places=3)
        q = int(re.search(r"Claude: назван[^\n]*?около (\d+) вопрос", t).group(1))
        thr = 0.05
        cs = [dict(cells[i % len(cells)], prompt_id=f"q{i}") for i in range(q)]
        lo, hi, _ = stats.prompt_interval(cs, method="wilson_t_prompts")
        self.assertLessEqual((hi - lo) / 2, thr)
        cs = [dict(cells[i % len(cells)], prompt_id=f"q{i}") for i in range(q - 1)]
        lo, hi, _ = stats.prompt_interval(cs, method="wilson_t_prompts")
        self.assertGreater((hi - lo) / 2, thr)
        self.assertIn("планировщик замера", t)   # the run planner's own figure is shown next to it

    def test_verifiable_summary_links_to_the_explanation(self):
        _, page = _load(LOFFICE)
        ver = section(page, "sec-verifiable")
        self.assertIn("недостаточно данных", ver)
        self.assertIn('href="#why-not-enough"', ver)

    def test_saii_wide_numbers_explained_ok_numbers_not(self):
        _, page = _load(SAII)
        t = text_of(block(page, "why-not-enough"))
        self.assertIn("Почему интервал широкий", t)
        self.assertIn("Claude: назван", t)
        self.assertNotIn("Claude: рекомендован", t)  # 0 of 65 has verdict ok

    def test_no_block_when_every_headline_number_is_ok(self):
        rep, _ = _load(LOFFICE)
        for h in rep["full"]["metrics"]["verifiable"]["headline"].values():
            for k in ("named", "recommended"):
                h[k]["verdict"] = "ok"
                h[k]["verdict_text"] = "вывод можно делать"
        page = dashboard.render(rep)
        self.assertNotIn('id="why-not-enough"', page)
        self.assertNotIn("Вывод делать рано", page)


# --------------------------------------------------------------------------- 2. the review queue as a gate
class ReviewGate(unittest.TestCase):
    def _gate(self, path):
        rep, page = _load(path)
        return rep, page, block(page, "review-gate")

    def test_gate_near_results_with_count_reason_and_consequence(self):
        for path in (SAII, LOFFICE):
            rep, page, gate = self._gate(path)
            n_open = sum(1 for q in rep["full"]["review_queue"]["items"] if q.get("status", "open") == "open")
            t = text_of(gate)
            self.assertIn(f"{n_open} ", t)
            self.assertIn("не входят ни в одно число отчёта", t)
            self.assertIn("ни один из них не посчитан как рекомендация", t)
            self.assertIn("не называет оффер по имени", t)
            self.assertNotIn("phrase_does_not_name_offer", t)
            hl = section(page, "sec-headline")
            self.assertIn('id="review-gate"', hl)   # in the results section, not in the method
            self.assertIn('href="#review-gate"', section(page, "sec-gates"))

    def test_each_item_has_answer_question_exact_phrase_and_choice(self):
        for path in (SAII, LOFFICE):
            rep, page, gate = self._gate(path)
            items = rep["full"]["review_queue"]["items"]
            amap = {a["answer_id"]: a for a in rep["full"]["answers"]}
            lis = re.findall(r'<li class="queue-item">.*?(?=<li class="queue-item">|</ol>)', gate, re.S)
            self.assertEqual(len(lis), len(items))
            for q, li in zip(items, lis):
                self.assertIn(f'data-answer="{q["answer_id"]}"', li) if 'data-answer=' in li else self.assertIn(q["answer_id"], li)
                a = amap[q["answer_id"]]
                self.assertIn(dashboard._esc(a["prompt_text"]), li)
                pos = dashboard.phrase_in_answer(q, a["raw_text"])
                self.assertIsNotNone(pos["raw"])
                self.assertEqual(a["raw_text"][pos["span"][0]:pos["span"][1]], pos["raw"])
                self.assertIn(f'<mark class="fact-mark">{dashboard._esc(pos["raw"])}</mark>', li)
                self.assertIn("принять", li)
                self.assertIn("отклонить", li)

    def test_no_queued_fact_counted_anywhere(self):
        for path in (SAII, LOFFICE):
            rep, page, _ = self._gate(path)
            full = rep["full"]
            nums: dict[str, set] = {}
            roles = full["metrics"].get("roles", {}).get("by_engine", {})
            for e, d in roles.items():
                nums.setdefault("offer", set()).update(d.get("recommendation_rate", {}).get("num_ids") or [])
            for e, d in full["metrics"].get("verifiable", {}).get("headline", {}).items():
                nums.setdefault("offer", set()).update(d["recommended"].get("num_ids") or [])
            for q in full["review_queue"]["items"]:
                if q.get("status", "open") != "open":
                    continue
                if q.get("offer_id", "offer") == "offer" and q.get("kind") == "recommendation":
                    self.assertNotIn(q["answer_id"], nums.get("offer", set()), (path.parent.name, q["fact_id"]))
            # the page's own count by offer drops every answer with a disputed fact about that offer
            facts = [{"answer_id": q["answer_id"], "offer_id": q.get("offer_id", "offer"), "kind": q.get("kind"),
                      "validation": {"status": "disputed"}} for q in full["review_queue"]["items"]]
            full["facts"] = facts
            for oid in {f["offer_id"] for f in facts}:
                shares = dashboard._page_offer_shares(full, oid)
                queued = {f["answer_id"] for f in facts if f["offer_id"] == oid}
                for d in shares.values():
                    self.assertFalse(queued & set(d["rec"]))
                    self.assertFalse(queued & set(d["den"]))

    def test_empty_queue_and_resolved_item(self):
        rep, _ = _load(SAII)
        rep["full"]["review_queue"] = {"open": 0, "items": [], "label": "нужен человек"}
        self.assertIn("Спорных фактов нет", text_of(block(dashboard.render(rep), "review-gate")))
        rep, _ = _load(SAII)
        rep["full"]["review_queue"]["items"][0].update({"status": "resolved", "resolution": {"decision": "reject"}})
        gate = text_of(block(dashboard.render(rep), "review-gate"))
        self.assertIn("решено: отклонён", gate)
        self.assertIn("6 фактов из ответов ждут человека", gate)


# --------------------------------------------------------------------------- 3. the phrase as it stands in the answer
class PhraseAsInAnswer(unittest.TestCase):
    RAW = "Intro. 1. **Loffice Wien** *(Schottenfeldgasse)* is good. End."

    def test_exact_markdown_differs_notfound(self):
        i = self.RAW.index("**Loffice")
        j = self.RAW.index(" is good")
        exact = dashboard.phrase_in_answer({"phrase": self.RAW[i:j], "span": [i, j]}, self.RAW)
        self.assertEqual((exact["match"], exact["raw"]), ("exact", self.RAW[i:j]))
        md = dashboard.phrase_in_answer({"phrase": "Loffice Wien (Schottenfeldgasse)", "span": [i, j]}, self.RAW)
        self.assertEqual(md["match"], "markdown_only")
        self.assertEqual(md["raw"], self.RAW[i:j])
        diff = dashboard.phrase_in_answer({"phrase": "Spaces Wien", "span": [i, j]}, self.RAW)
        self.assertEqual(diff["match"], "differs")
        nf = dashboard.phrase_in_answer({"phrase": "not there"}, self.RAW)
        self.assertEqual(nf["match"], "not_found")
        found = dashboard.phrase_in_answer({"phrase": "is good"}, self.RAW)
        self.assertEqual(found["span"], [j + 1, j + 8])

    def test_p2_phrase_raw_and_flag_are_preferred(self):
        item = {"phrase": "Loffice Wien", "phrase_raw": "**Loffice Wien**", "phrase_markdown_only": True, "span": [999, 1000]}
        pos = dashboard.phrase_in_answer(item, self.RAW)
        self.assertEqual(pos["raw"], "**Loffice Wien**")
        self.assertEqual(pos["match"], "markdown_only")
        self.assertEqual(pos["span"], [self.RAW.index("**Loffice"), self.RAW.index("**Loffice") + 16])
        item["phrase_markdown_only"] = False
        self.assertEqual(dashboard.phrase_in_answer(item, self.RAW)["match"], "differs")

    def test_click_path_shows_the_stored_span_slice(self):
        rep, page = _load(LOFFICE)
        ver = section(page, "sec-verifiable")
        amap = {a["answer_id"]: a for a in rep["full"]["answers"]}
        cp = rep["full"]["metrics"]["verifiable"]["click_path"]
        self.assertTrue(cp)
        for c in cp:
            raw = amap[c["answer_id"]]["raw_text"]
            s0, s1 = c["span"]
            want = raw[s0:s1]
            self.assertIn(f'<blockquote class="phrase-raw">{dashboard._esc(want)}</blockquote>', ver)
            self.assertIn(f'<mark class="fact-mark">{dashboard._esc(want)}</mark>', ver)

    def test_phrase_raw_reaches_the_page_and_the_drawer(self):
        self.assertIn("phrase_raw", dashboard.FACT_ALLOW)
        self.assertIn("f.phrase_raw", dashboard.JS)
        self.assertIn("verifiable.click_path", dashboard.JS)  # highlights work without a facts table


# --------------------------------------------------------------------------- 5. nothing of the operator in the new blocks
class NewBlocksArePublic(unittest.TestCase):
    PAT = re.compile(r"/Users/|/home/|PERMISSION_DENIED|agy-doctor|AGY_SIGNAL|usage limit|hit your|logged in as|"
                     r"GEOLAB_|python3 |--yes|operator_log|runs\.jsonl", re.I)

    def test_lead_why_gate_clickpath_have_no_operator_details(self):
        for path in (SAII, LOFFICE):
            _, page = _load(path)
            for bid in ("lead", "why-not-enough", "review-gate"):
                self.assertIsNone(self.PAT.search(block(page, bid)), (path.parent.name, bid))
            self.assertIsNone(self.PAT.search(section(page, "sec-verifiable")))

    def test_poisoned_answer_text_is_masked_in_the_queue(self):
        rep, _ = _load(SAII)
        q = rep["full"]["review_queue"]["items"][0]
        for a in rep["full"]["answers"]:
            if a["answer_id"] == q["answer_id"]:
                a["raw_text"] = "see /Users/jdoe/secret.txt " + a["raw_text"] + " <script>alert(1)</script>"
        gate = block(dashboard.render(rep), "review-gate")
        self.assertNotIn("/Users/jdoe", gate)
        self.assertNotIn("<script>alert", gate)


class FollowUps(unittest.TestCase):
    def test_fact_rows_feed_the_drawer_and_the_page_count(self):
        self.assertIn("f.fact_rows", dashboard.JS)
        self.assertIn("validation_status", dashboard.JS)
        rep, _ = _load(LOFFICE)
        rows = rep["full"].get("fact_rows")
        if not rows:
            self.skipTest("report has no fact_rows yet")
        facts = dashboard._facts_list(rep["full"])
        self.assertEqual(len(facts), len(rows))
        disputed = [f for f in facts if f.get("validation_status") == "disputed"]
        for f in disputed:
            self.assertEqual(f["validation"]["status"], "disputed")
        # the embedded page data keeps the rows (allow-list) with span and phrase_raw
        pub = dashboard.public_report(rep)["full"]["fact_rows"][0]
        for k in ("span", "phrase_raw", "validation_status", "answer_id"):
            self.assertIn(k, pub)
        # a queue answer's fact is in the rows with a span inside the answer
        q = rep["full"]["review_queue"]["items"][0]
        amap = {a["answer_id"]: a for a in rep["full"]["answers"]}
        mine = [f for f in rows if f["answer_id"] == q["answer_id"] and f.get("span")]
        self.assertTrue(mine)
        raw = amap[q["answer_id"]]["raw_text"]
        for f in mine:
            self.assertEqual(raw[f["span"][0]:f["span"][1]], f["phrase_raw"])

    def test_p2_markdown_flag(self):
        raw = "a **Loffice Wien** b"
        it = {"phrase": "Loffice Wien", "phrase_raw": "**Loffice Wien**", "phrase_differs": True,
              "phrase_differs_markdown_only": True, "span": [2, 18]}
        self.assertEqual(dashboard.phrase_in_answer(it, raw)["match"], "markdown_only")
        it["phrase_differs_markdown_only"] = False
        self.assertEqual(dashboard.phrase_in_answer(it, raw)["match"], "differs")

    def test_also_named_apart_from_confirmed_alternatives(self):
        rep, page = _load(LOFFICE)
        ci = rep["headline_v2"]["competitor_instead"]
        if not ci.get("also_named_unconfirmed"):
            self.skipTest("no also_named_unconfirmed in the report")
        b = block(page, "also-named")
        t = text_of(b)
        self.assertIn(f'{ci["overall"]["k"]} из {ci["overall"]["n"]}', t.split("Также названы")[0])
        self.assertIn("Подтверждённые альтернативы", t)
        unconf = re.search(r'<div class="also-unconfirmed">.*?</ul>', b, re.S).group(0)
        for a in ci["also_named_unconfirmed"]:
            self.assertIn(f'{dashboard._esc(a["name"])}: {a["k"]} из {a["n"]}', unconf)
        self.assertIn("Это не конкуренты", t)
        heading = re.search(r"<strong>(.*?)</strong>", unconf).group(1)
        self.assertNotIn("онкурент", heading)                       # the list is never titled as competitors
        self.assertNotIn("онкурент", re.search(r"<ul.*?</ul>", unconf, re.S).group(0))
        self.assertIn('id="also-named"', section(page, "sec-headline"))
        for sid in ("sec-header", "sec-headline"):
            self.assertNotIn("мощность 80%", section(page, sid))   # mde_method_note stays out of the results

    def test_measured_offer_named_in_header(self):
        rep, page = _load(LOFFICE)
        focus = rep["full"]["offer"].get("focus")
        if not focus:
            self.skipTest("no offer.focus")
        hdr = text_of(section(page, "sec-header"))
        self.assertIn(f"Измерено предложение: {focus}", hdr)
        self.assertIn(rep["full"]["offer"]["url"], hdr)
        _, spage = _load(SAII)
        self.assertNotIn("Измерено предложение", spage)


if __name__ == "__main__":
    unittest.main()
