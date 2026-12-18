"""F8 (13.12): the meeting-room measurement as the worked example of the verifiable-measurement mode.

Runs on the saved data only (no model, no network): the funnel adds up, every headline denominator equals the
answers behind it, every fact phrase occurs in its answer, branded question types stay out of the non-branded
headline, the gate summary carries the provenance sentence of the 13.12 incident, and the client-facing files carry
no operator strings. Skips when the measurement or its analysis is not on disk."""
import json
import re
import unittest
from pathlib import Path

from geolab.facts import find_phrase, normalise_ws
from geolab.metrics import USABLE

ROOT = Path(__file__).resolve().parents[1]
MID = "m-loffice-at-20261213-140015"
M = ROOT / "data" / "measurements" / MID
DRAFT = ROOT / "data" / "drafts" / "loffice-delphi-meetingraum"
BRANDED = {"p09", "p10", "p15", "p16"}

OPERATOR_TEXT = [
    ("home path", re.compile(r"(/Users/[^/\s\"']+/|/home/[^/\s\"']+/|/private/var/|/var/folders/|~/\.(claude|gemini))")),
    ("command", re.compile(r"python3 -m|--setting-sources|--dangerously|--yolo\b|--output-format|\bclaude -p\b|"
                           r"\bgemini -p\b|GEOLAB_[A-Z_]+")),
    ("usage limit", re.compile(r"hit your|usage limit|out of usage|resets \d|5-hour limit|rate.?limit|лимит использования|"
                               r"лимит исполнителя", re.I)),
    ("permission error", re.compile(r"PERMISSION_DENIED|AGY_SIGNAL|agy-doctor|permission denied|tool_refused|"
                                    r"отказал в инструменте|отказался выполнить|нет разрешения", re.I)),
    ("traceback", re.compile(r"Traceback \(most recent call last\)")),
]


def _read(p):
    return json.loads(Path(p).read_text(encoding="utf-8"))


def _answers():
    return {a["answer_id"]: a for a in (_read(f) for f in sorted((M / "answers").glob("*.json")))}


def _client_html_text(html: str) -> str:
    """The page without its fixed script code; embedded JSON data blocks are kept (they are client data)."""
    keep = re.findall(r"<script[^>]*type=\"application/(?:ld\+)?json\"[^>]*>.*?</script>", html, re.S)
    body = re.sub(r"<script\b.*?</script>", " ", html, flags=re.S)
    return body + "\n".join(keep)


@unittest.skipUnless((M / "metrics.json").exists() and (M / "report.json").exists(), "meeting-room analysis not on disk")
class TestMeetingRoomCase(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.metrics = _read(M / "metrics.json")
        cls.v = cls.metrics.get("verifiable") or {}
        cls.rep = _read(M / "report.json")
        cls.answers = _answers()
        cls.facts = _read(M / "facts.json") if (M / "facts.json").exists() else None
        cls.prompts = {p["id"]: p for p in _read(M / "prompts.json")["prompts"]}

    def test_block_present(self):
        self.assertTrue(self.v, "metrics.verifiable missing")
        self.assertNotIn("error", self.v)
        self.assertIn("verifiable", self.rep["full"]["metrics"])

    def test_funnel_adds_up(self):
        f = self.v["funnel"]
        o = f["overall"]
        self.assertEqual((o["planned"], o["received"], o["answered"], o["collection_error"], o["not_finished"],
                          o["lost_in_incident"]), (92, 88, 76, 7, 5, 4))
        st = [a.get("status") for a in self.answers.values()]
        self.assertEqual(o["received"], len(self.answers))
        self.assertEqual(o["answered"], sum(1 for s in st if s in USABLE))
        for scope, d in [("overall", o)] + list(f["by_engine"].items()):
            self.assertEqual(d["planned"], d["received"] + d["lost_in_incident"], scope)
            self.assertEqual(d["received"], d["answered"] + d["collection_error"] + d["no_ai_block"] + d["not_finished"],
                             scope)
            self.assertEqual(d["names_offer_or_confirmed_alternative"], d["labelled"] + d["not_labelled"], scope)
            self.assertTrue(d["adds_up"], scope)
        for k in ("planned", "received", "answered", "collection_error", "not_finished", "lost_in_incident", "labelled",
                  "disputed_facts"):
            self.assertEqual(o[k], sum(d[k] for d in f["by_engine"].values()), k)
        # the lost answers are exactly the four planned answers of p02, none of them on disk
        self.assertFalse([a for a in self.answers if "-p02-" in a])
        # the same numbers reach the report's funnel
        rf = self.rep["full"]["funnel"]["overall"]
        self.assertEqual((rf["planned"], rf["received"], rf["answered"], rf["lost_in_incident"]), (92, 88, 76, 4))
        if self.facts:
            disputed = sum(1 for x in self.facts["facts"] if (x.get("validation") or {}).get("status") == "disputed")
            self.assertEqual(o["disputed_facts"], disputed)
            self.assertEqual(len(_read(M / "review_queue.json")), disputed)

    def test_headline_denominators_are_the_answers_behind_them(self):
        per = (self.facts or {}).get("per_answer") or {}
        for e, h in self.v["headline"].items():
            behind = sorted(aid for aid, a in self.answers.items()
                            if a["engine"] == e and a.get("status") in USABLE and a.get("set", "base") == "base"
                            and a.get("family") == "non_branded" and not a.get("branded"))
            named, rec = h["named"], h["recommended"]
            self.assertEqual(sorted(named["den_ids"]), behind, e)
            self.assertEqual(named["n"], len(behind), e)
            self.assertEqual(named["k"], len(named["num_ids"]), e)
            # recommended: same answers minus disputed / unlabelled mentions, which leave the denominator
            self.assertEqual(sorted(rec["den_ids"]), sorted(set(behind) - set(rec.get("excluded_ids") or [])), e)
            self.assertEqual(rec["n"], len(rec["den_ids"]))
            # a mention is never counted as a recommendation: every recommended answer has the role in a valid fact
            for aid in rec["num_ids"]:
                self.assertEqual(((per.get(aid) or {}).get("offer") or {}).get("role"), "recommended", aid)
                self.assertIn(aid, named["num_ids"])
            self.assertIn(named["verdict"], ("ok", "wide", "not_enough_data"))
            self.assertTrue(named.get("verdict_text"))
            self.assertIn("ответов", named["denominator"])
        # headline sentences quote the same k and n
        for s, (e, h) in zip(self.v["headline_sentences"], self.v["headline"].items()):
            self.assertIn("в %d из %d" % (h["named"]["k"], h["named"]["n"]), s)
            self.assertIn("в %d из %d" % (h["recommended"]["k"], h["recommended"]["n"]), s)

    def test_branded_types_outside_the_non_branded_headline(self):
        for e, h in self.v["headline"].items():
            pids = {self.answers[a]["prompt_id"] for a in h["named"]["den_ids"]}
            self.assertFalse(pids & BRANDED, e)
        qt = self.v["by_question_type"]
        for t in ("comparison", "single_choice"):
            self.assertTrue(qt[t]["branded"])
            self.assertFalse(qt[t]["in_headline"])
        for t in ("open_search", "ranking", "condition", "purchase"):
            self.assertFalse(qt[t]["branded"])
            self.assertTrue(qt[t]["in_headline"])
        # the per-type named counts of the non-branded types add up to the headline
        for e, h in self.v["headline"].items():
            k = sum(qt[t]["by_engine"].get(e, {}).get("named", {}).get("k") or 0
                    for t in ("open_search", "ranking", "condition", "purchase"))
            n = sum(qt[t]["by_engine"].get(e, {}).get("named", {}).get("n") or 0
                    for t in ("open_search", "ranking", "condition", "purchase"))
            self.assertEqual((k, n), (h["named"]["k"], h["named"]["n"]), e)

    @unittest.skipUnless((M / "facts.json").exists(), "facts table not on disk")
    def test_fact_phrases_occur_in_their_answers(self):
        """'Verbatim' as the validator defines it: the phrase occurs in the answer with whitespace runs collapsed and
        markdown '*' / '`' ignored; the stored span points at it."""
        facts = self.facts["facts"]
        self.assertTrue(facts)
        for x in facts:
            raw = self.answers[x["answer_id"]]["raw_text"]
            self.assertIsNotNone(find_phrase(raw, x["phrase"]), x["fact_id"])
            s, e = x["span"]
            self.assertEqual(normalise_ws(raw[s:e])[0], normalise_ws(x["phrase"])[0], x["fact_id"])
            if (x.get("validation") or {}).get("status") == "valid":
                self.assertIn(x["offer_id"], ["offer", "alt-01", "alt-05", "alt-07", "alt-10"])
                cites = {c.get("url") if isinstance(c, dict) else c
                         for c in self.answers[x["answer_id"]].get("citations") or []}
                for u in x.get("cited_urls") or []:
                    self.assertTrue(any(u.rstrip("/") == str(c).rstrip("/") for c in cites), (x["fact_id"], u))

    def test_click_path(self):
        cp = self.v["click_path"]
        total = sum(h["named"]["k"] + h["recommended"]["k"] for h in self.v["headline"].values())
        self.assertEqual(len(cp), total)
        for c in cp:
            a = self.answers[c["answer_id"]]
            self.assertEqual(c["question"], self.prompts[c["prompt_id"]]["text"])
            if c.get("phrase"):
                self.assertIsNotNone(find_phrase(a["raw_text"], c["phrase"]), c["answer_id"])

    def test_alternatives_and_stability(self):
        al = self.v["alternatives"]
        self.assertEqual([a["offer_id"] for a in al["confirmed"]], ["alt-01", "alt-05", "alt-07", "alt-10"])
        self.assertEqual(len(al["rejected_or_unverified"]), 6)
        self.assertTrue(all(a["reason"] for a in al["rejected_or_unverified"]))
        st = self.v["stability"]
        self.assertEqual(st["prompt_ids"], ["p01", "p05", "p11"])
        self.assertEqual(len(st["cells"]), 6)

    def test_gate_summary_carries_the_provenance_sentence(self):
        g = self.v["gates"]
        self.assertTrue(g["restored"])
        self.assertEqual(g["lost_prompt_ids"], ["p02"])
        self.assertFalse(g["hash_reverifiable"])
        self.assertIn("восстановлены после сбоя", g["provenance_sentence"])
        self.assertIn("хеш плана перепроверить нельзя", g["provenance_sentence"])
        self.assertIn("restored after an incident", g["provenance_sentence_en"])
        html = (M / "report.html").read_text(encoding="utf-8")
        self.assertIn("хеш плана перепроверить нельзя", html)
        self.assertIn('id="sec-verifiable"', html)

    def test_client_files_carry_no_operator_strings(self):
        texts = {"report.json": (M / "report.json").read_text(encoding="utf-8"),
                 "report.html": _client_html_text((M / "report.html").read_text(encoding="utf-8"))}
        for name, t in texts.items():
            hits = [(label, rx.search(t).group(0)) for label, rx in OPERATOR_TEXT if rx.search(t)]
            self.assertEqual(hits, [], name)
        for a in self.rep["full"]["answers"]:
            if a.get("status") not in USABLE:
                self.assertEqual(a.get("error_category"), "not_received", a["answer_id"])


@unittest.skipUnless((DRAFT / "prompts.json").exists(), "draft prompts.json not on disk")
class TestMeetingRoomDraft(unittest.TestCase):

    def test_draft_records(self):
        pr = _read(DRAFT / "prompts.json")
        lost = [p for p in pr["prompts"] if p.get("lost_in_incident")]
        self.assertEqual([p["id"] for p in lost], ["p02"])
        self.assertTrue(all(p.get("text") for p in pr["prompts"] if not p.get("lost_in_incident")))
        mp = {p["id"]: p["text"] for p in _read(M / "prompts.json")["prompts"]}
        for p in pr["prompts"]:
            if p["id"] in mp:
                self.assertEqual(p["text"], mp[p["id"]])
        for n in ("gates.json", "confirmation.json", "plan_version.json", "alternatives.json"):
            d = _read(DRAFT / n)
            self.assertTrue(d.get("restored"), n)
            self.assertTrue(d.get("copied_to_draft"), n)
        ap = _read(DRAFT / "approvals.json")
        self.assertTrue(all(a.get("restored") and a.get("copied_to_draft") for a in ap))
        self.assertEqual(_read(DRAFT / "plan_version.json")["content_hash"], _read(M / "plan_version.json")["content_hash"])
        self.assertEqual(sorted(a["offer_id"] for a in _read(DRAFT / "alternatives.json")["alternatives"]
                                if a["status"] == "confirmed"), ["alt-01", "alt-05", "alt-07", "alt-10"])


if __name__ == "__main__":
    unittest.main()
