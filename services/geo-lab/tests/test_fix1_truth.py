"""FIX1 points 7, 8, 9 (EXPERT_GEO_R2 B8, B9, C, E): who confirmed the meeting-room alternatives, the reworked
recommendations, the entity corrections and the page source without recovery notes; the headline numbers stay.
Both saved measurements are copied to a temp data root and rebuilt from stored model work (analyse with
reuse_model_work, no facts step, no fetch, no model). Before FIX1: "их подтвердил человек на шаге 1" on the page,
SAII rec-3 asked to name the look-alike on the homepage, rec-6 had "из 0 проверенных" and a schema step, rec-2
counted URLs ("meetup.com (60 отв.)" of 51 answers), meeting-room rec-1/rec-4 pointed at regus.com and
spacesworks.com, "не измерено" stood three times on every evidence line, Bezirk/Hauptbahnhof/VAT were
organisations, "Cursor Hackathon Vienna" carried "Grok Build Hackathon Vienna" and "WU Campus", and the page
embedded "restored by E2 ...", "STATE_LOG.md line of LEAD-B2" and "_status/recovery/...jsonl"."""
import json
import os
import re
import shutil
import tempfile
import unittest
from pathlib import Path

os.environ["GEOLAB_NO_LIVE"] = "1"

from geolab import pipeline  # noqa: E402
from geolab.report import render_headline_text  # noqa: E402
from geolab.store import Store  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data"
SAII = "m-saii-at-20261212-200050"
LOFFICE = "m-loffice-at-20261213-140015"


@unittest.skipUnless((DATA / "measurements" / LOFFICE / "report.json").exists(), "saved measurements missing")
class TestFix1Truth(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._saved = {k: os.environ.get(k) for k in ("GEOLAB_RUNS", "GEOLAB_DATA")}
        cls.tmp = tempfile.mkdtemp(prefix="geolab-fix1-truth-")
        os.environ["GEOLAB_RUNS"] = os.path.join(cls.tmp, "runs.jsonl")
        root = Path(cls.tmp) / "data"
        (root / "measurements").mkdir(parents=True)
        for m in (SAII, LOFFICE):
            shutil.copytree(DATA / "measurements" / m, root / "measurements" / m)
        os.environ["GEOLAB_DATA"] = str(root)
        cls.store = Store(root)
        cls.rep = {m: pipeline.analyse(m, store=cls.store, llm=None, reuse_model_work=True, do_facts=False, fetch=False)
                   for m in (SAII, LOFFICE)}
        cls.html = {m: (root / "measurements" / m / "report.html").read_text(encoding="utf-8") for m in (SAII, LOFFICE)}
        cls.recs = {m: cls.store.read_json(m, "recommendations") for m in (SAII, LOFFICE)}

    @classmethod
    def tearDownClass(cls):
        for k, v in cls._saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def test_headline_numbers_do_not_move(self):
        s = render_headline_text(self.rep[SAII])
        for want in ("Claude называет «SAII» в 13 из 65", "рекомендует в 0 из 65", "Gemini называет «SAII» в 14 из 71",
                     "рекомендует в 8 из 67", "Gemini: 11 из 14"):
            self.assertIn(want, s)
        s = render_headline_text(self.rep[LOFFICE])
        for want in ("Claude называет «LOFFICE» в 0 из 30", "Gemini называет «LOFFICE» в 7 из 23", "рекомендует в 0 из 23",
                     "в 15 из 53 ответов"):
            self.assertIn(want, s)

    # ---- point 7
    def test_page_and_readme_say_who_confirmed(self):
        h = self.html[LOFFICE]
        self.assertNotIn("подтвердил человек на шаге 1", h)
        self.assertIn("подтверждение человеком ещё не получено", h)
        self.assertIn("каждую альтернативу по странице проверила модель", h)
        readme = (ROOT / "README.md").read_text(encoding="utf-8")
        self.assertNotIn("Человек подтвердил предложение и альтернативы", readme)
        self.assertIn("Подтверждение человеком ещё не получено", readme)

    # ---- point 8
    def test_saii_recommendations(self):
        recs = self.recs[SAII]
        acts = " ".join(r["action"] for r in recs)
        self.assertNotIn("отличается от «AI Society Vienna»", acts)
        ident = next(r for r in recs if r["tactic_key"] == "identity_disambiguation")
        self.assertNotIn("alternateName", ident["action"])
        self.assertNotIn("из 0 проверенных", ident["why"])
        self.assertNotIn("otterly-exp-008", ident["evidence_ids"])
        claude = next(r for r in recs if r["tactic_key"] == "competitor_instead_sources" and r["engines"] == ["claude-cli"])
        counts = [int(k) for k, n in re.findall(r"\((\d+) из (\d+) отв\.\)", claude["action"])]
        self.assertTrue(counts and max(counts) <= 51, claude["action"])
        self.assertIn("домен считается один раз на ответ", claude["action"])
        imp = next(r for r in recs if r["tactic_key"] == "impressum_fill")
        self.assertIn("saii.at/impressum", imp["action"])
        self.assertTrue(any("0 знаков" in d for d in imp["data_points"]))
        self.assertTrue(any("3 DEC" in d for d in imp["data_points"]))

    def test_meeting_room_recommendations_send_no_one_to_rivals(self):
        recs = self.recs[LOFFICE]
        acts = " ".join(r["action"] for r in recs)
        for rival in ("regus.com", "spacesworks.com", "livezoku.com"):
            self.assertNotIn(rival, acts)
        self.assertFalse([r for r in recs if r["tactic_key"] == "competitor_instead_sources"])

    def test_evidence_lines_say_one_thing(self):
        for m in (SAII, LOFFICE):
            metas = re.findall(r'<div class="cell-sub ev-meta">(.*?)</div>', self.html[m])
            self.assertTrue(metas)
            self.assertFalse([x for x in metas if "не измерено" in x], m)

    # ---- point 9
    def test_entities_and_page_source(self):
        names = {e["name"] for e in self.store.read_json(LOFFICE, "entities")["entities"]}
        self.assertFalse(names & {"Bezirk", "Hauptbahnhof", "VAT"})
        cursor = next(e for e in self.store.read_json(SAII, "entities")["entities"]
                      if e["name"] == "Cursor Hackathon Vienna")
        self.assertFalse({"Grok Build Hackathon Vienna", "WU Campus"} & set(cursor["aliases"]))
        for pat in ("restored by", "STATE_LOG", "_status/recovery", "E3 probe"):
            self.assertNotIn(pat, self.html[LOFFICE], pat)
        also = [c["name"] for c in (self.rep[LOFFICE]["headline_v2"]["competitor_instead"] or {})
                .get("also_named_unconfirmed") or []]
        self.assertFalse({"Bezirk", "Hauptbahnhof", "VAT"} & set(also))
        rep = json.loads((Path(os.environ["GEOLAB_DATA"]) / "measurements" / LOFFICE / "report.json").read_text())
        self.assertTrue(rep["full"]["confirmation"]["restored"]["restored"])


if __name__ == "__main__":
    unittest.main()
