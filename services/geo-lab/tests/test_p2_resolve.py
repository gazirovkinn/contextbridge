"""P2 follow-up: `geolab resolve <mid> <fact_id> accept|reject --by NAME [--role ROLE] [--note TEXT]` on a COPY of the
meeting-room measurement in a temp data root (the saved measurements keep all 24 open items). Accepting a disputed
recommendation of a confirmed alternative puts that answer into the alternative's denominator and numerator after a
no-model rebuild; rejecting leaves it out of every rate. Unknown or already decided ids are refused."""
import contextlib
import io
import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path

os.environ["GEOLAB_NO_LIVE"] = "1"

from geolab import pipeline  # noqa: E402
from geolab.cli import main as cli_main  # noqa: E402
from geolab.store import Store  # noqa: E402

DATA = Path(__file__).resolve().parents[1] / "data"
LOFFICE = "m-loffice-at-20261213-140015"
ACCEPT = "a-gemini-p07-r2:alt-07:recommendation:0"
REJECT = "a-claude-cli-p13-r1:alt-07:recommendation:0"


def cli(*argv):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        rc = cli_main(list(argv))
    return rc, out.getvalue(), err.getvalue()


@unittest.skipUnless((DATA / "measurements" / LOFFICE).exists(), "saved measurements not present")
class TestResolveOnCopy(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.mkdtemp(prefix="geolab-p2r-")
        self._saved = {k: os.environ.get(k) for k in ("GEOLAB_DATA", "GEOLAB_RUNS")}
        root = Path(self._tmp) / "data"
        shutil.copytree(DATA / "measurements" / LOFFICE, root / "measurements" / LOFFICE)
        os.environ["GEOLAB_DATA"] = str(root)
        os.environ["GEOLAB_RUNS"] = os.path.join(self._tmp, "runs.jsonl")
        self.store = Store(root)
        self.saved_queue = (DATA / "measurements" / LOFFICE / "review_queue.json").read_text()

    def tearDown(self):
        for k, v in self._saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        shutil.rmtree(self._tmp, ignore_errors=True)
        # the saved measurement is untouched
        self.assertEqual((DATA / "measurements" / LOFFICE / "review_queue.json").read_text(), self.saved_queue)

    def nums(self):
        m = self.store.read_json(LOFFICE, "metrics")
        alt = {a["offer_id"]: a for a in m["verifiable"]["alternatives"]["confirmed"]}["alt-07"]["by_engine"]
        r = self.store.read_json(LOFFICE, "report")
        return {"alt07_gemini": (alt["gemini"]["k"], alt["gemini"]["n"]),
                "alt07_claude": (alt["claude-cli"]["k"], alt["claude-cli"]["n"]),
                "instead": (m["competitor_instead"]["overall"]["k"], m["competitor_instead"]["overall"]["n"]),
                "headline": {e: (h["named"]["k"], h["named"]["n"], h["recommended"]["k"], h["recommended"]["n"])
                             for e, h in m["verifiable"]["headline"].items()},
                "open": r["full"]["review_queue"]["open"]}

    def rebuild(self):
        pipeline.analyse(LOFFICE, store=self.store, llm=None, fetch=False, reuse_model_work=True, write_html=False)

    def test_accept_then_reject(self):
        before = self.nums()
        self.assertEqual(before["open"], 24)
        rc, out, err = cli("resolve", LOFFICE, ACCEPT, "accept", "--by", "test", "--note", "checked")
        self.assertEqual(rc, 0, err)
        self.assertIn("в знаменатель", out)
        item = next(x for x in json.loads(self.store.path(LOFFICE, "review_queue.json").read_text())
                    if x["fact_id"] == ACCEPT)
        self.assertEqual((item["status"], item["resolution"]["by"], item["resolution"]["note"]),
                         ("resolved", "test", "checked"))
        self.assertTrue(item["resolution"]["at"])
        self.rebuild()
        a = self.nums()
        self.assertEqual(a["open"], 23)
        self.assertEqual(a["alt07_gemini"], (before["alt07_gemini"][0] + 1, before["alt07_gemini"][1] + 1))
        self.assertEqual(a["instead"][0], before["instead"][0] + 1)
        self.assertEqual(a["headline"], before["headline"])          # the offer's headline does not move
        rc, out, err = cli("resolve", LOFFICE, REJECT, "reject", "--by", "test")
        self.assertEqual(rc, 0, err)
        self.assertIn("в долю ничего не входит", out)
        self.rebuild()
        r = self.nums()
        self.assertEqual(r["open"], 22)
        self.assertEqual({k: v for k, v in r.items() if k != "open"}, {k: v for k, v in a.items() if k != "open"})

    def test_refusals(self):
        self.assertEqual(cli("resolve", LOFFICE, "no-such-fact", "accept", "--by", "t")[0], 8)
        self.assertEqual(cli("resolve", LOFFICE, REJECT, "reject", "--by", "t")[0], 0)
        rc, _, err = cli("resolve", LOFFICE, REJECT, "accept", "--by", "t")
        self.assertEqual(rc, 8)
        self.assertIn("already decided", err)
        valid = next(f["fact_id"] for f in json.loads(self.store.path(LOFFICE, "facts.json").read_text())["facts"]
                     if f["validation"]["status"] == "valid")
        self.assertEqual(cli("resolve", LOFFICE, valid, "accept", "--by", "t")[0], 8)

    def test_queue_items_in_report_carry_span_and_raw_slice(self):
        from geolab import report as R
        rep = R.build_report(self.store, LOFFICE, write=False)
        items = rep["full"]["review_queue"]["items"]
        self.assertEqual(len(items), 24)
        for x in items:
            for k in ("span", "phrase_raw", "phrase_differs", "phrase_differs_markdown_only"):
                self.assertIn(k, x)
            self.assertIsNotNone(x["phrase_raw"])


if __name__ == "__main__":
    unittest.main()
