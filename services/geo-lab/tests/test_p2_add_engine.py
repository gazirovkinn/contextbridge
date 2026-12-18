"""P2 point 5: `geolab add-engine <mid> --engine xai [--reps N] [--questions headline|all] [--yes]`.
Count mode on the two saved measurements (read only, nothing called); one mock-engine run on a copy of the meeting-room
measurement in a temp data root (never on the saved ones). Before P2: SAII counted 44 questions (88 calls) and the
meeting-room measurement raised "prompts.json ... lacks p02"."""
import contextlib
import io
import os
import shutil
import tempfile
import unittest
from pathlib import Path

os.environ["GEOLAB_NO_LIVE"] = "1"

from geolab import pipeline  # noqa: E402
from geolab.cli import add_engine_count_lines, main as cli_main  # noqa: E402
from geolab.store import Store  # noqa: E402

DATA = Path(__file__).resolve().parents[1] / "data"
SAII = "m-saii-at-20261212-200050"
LOFFICE = "m-loffice-at-20261213-140015"


class RunsEnv(unittest.TestCase):
    """runs.jsonl replaced by a temp file with a known number of lines (the real one is never touched)."""
    lines = 416

    def setUp(self):
        self._tmp = tempfile.mkdtemp(prefix="geolab-p2-")
        self._saved = {k: os.environ.get(k) for k in ("GEOLAB_RUNS", "GEOLAB_CALL_CAP", "GEOLAB_DATA")}
        runs = os.path.join(self._tmp, "runs.jsonl")
        with open(runs, "w") as fh:
            fh.write("{}\n" * self.lines)
        os.environ["GEOLAB_RUNS"] = runs
        os.environ.pop("GEOLAB_CALL_CAP", None)

    def tearDown(self):
        for k, v in self._saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        shutil.rmtree(self._tmp, ignore_errors=True)


@unittest.skipUnless((DATA / "measurements" / SAII).exists(), "saved measurements not present")
class TestCountOnSavedMeasurements(RunsEnv):
    def setUp(self):
        super().setUp()
        self.store = Store(DATA)
        self.n_answers = {m: len(list(self.store.iter_answers(m))) for m in (SAII, LOFFICE)}

    def tearDown(self):
        for m, n in self.n_answers.items():  # nothing written
            self.assertEqual(len(list(self.store.iter_answers(m))), n)
        super().tearDown()

    def test_saii_headline_is_32_questions_64_calls(self):
        info = pipeline.add_engine(self.store, SAII, "xai")
        self.assertEqual((info["prompts"], info["reps"], info["calls_to_make"]), (32, 2, 64))
        self.assertEqual(info["skipped"], [])
        prompts = {p["id"]: p for p in self.store.read_json(SAII, "prompts")["prompts"]}
        self.assertTrue(all(prompts[i]["family"] == "non_branded" and not prompts[i].get("slice")
                            for i in info["prompt_ids"]))
        self.assertEqual((info["runs_lines"], info["cap"], info["fits"]), (416, 480, True))
        self.assertFalse(info["started"])

    def test_saii_all_is_44_questions_and_does_not_fit(self):
        info = pipeline.add_engine(self.store, SAII, "xai", questions="all")
        self.assertEqual((info["prompts"], info["calls_to_make"], info["fits"]), (44, 88, False))

    def test_loffice_skips_p02_and_names_it(self):
        info = pipeline.add_engine(self.store, LOFFICE, "xai")
        self.assertEqual(info["skipped"], [{"id": "p02", "reason": "нет текста в prompts.json"}])
        self.assertEqual((info["prompts"], info["calls_to_make"]), (15, 30))
        info = pipeline.add_engine(self.store, LOFFICE, "xai", questions="all")
        self.assertEqual((info["prompts"], info["calls_to_make"]), (19, 38))
        self.assertNotIn("p02", info["prompt_ids"])

    def test_count_lines_say_cap_fit_and_mock_only(self):
        info = pipeline.add_engine(self.store, LOFFICE, "xai")
        text = "\n".join(add_engine_count_lines(info))
        for s in ("вопросов 15 x повторов 2", "вызовов будет сделано: 30", "p02", "runs.jsonl сейчас: 416 строк",
                  "лимит 480", "помещается", "только на заглушке"):
            self.assertIn(s, text)

    def test_cli_count_mode_on_saii(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
            os.environ["GEOLAB_DATA"] = str(DATA)
            rc = cli_main(["add-engine", SAII, "--engine", "xai"])
        self.assertEqual(rc, 0)
        self.assertIn("вопросов 32 x повторов 2 = 64 попыток", out.getvalue())
        self.assertIn("ничего не вызвано", out.getvalue())


@unittest.skipUnless((DATA / "measurements" / LOFFICE).exists(), "saved measurements not present")
class TestMockRunOnFixtureCopy(RunsEnv):
    lines = 0

    def setUp(self):
        super().setUp()
        root = Path(self._tmp) / "data"
        (root / "measurements").mkdir(parents=True)
        shutil.copytree(DATA / "measurements" / LOFFICE, root / "measurements" / "m-fixture-p2")
        self.store = Store(root)
        self.mid = "m-fixture-p2"

    def test_mock_engine_wave_asks_headline_questions_only(self):
        before = {a["answer_id"]: a.get("ts") for a in self.store.iter_answers(self.mid)}
        info = pipeline.add_engine(self.store, self.mid, "mock-b", reps=1, yes=True, log=lambda m: None)
        self.assertTrue(info["started"])
        new = [a for a in self.store.iter_answers(self.mid) if a.get("engine") == "mock-b"]
        self.assertEqual(len(new), 15)
        self.assertNotIn("p02", {a["prompt_id"] for a in new})
        prompts = {p["id"]: p for p in self.store.read_json(self.mid, "prompts")["prompts"]}
        self.assertFalse(any(prompts[a["prompt_id"]].get("branded") for a in new))
        after = {a["answer_id"]: a.get("ts") for a in self.store.iter_answers(self.mid) if a.get("engine") != "mock-b"}
        self.assertEqual(after, before)
        wave = self.store.read_json(self.mid, "plan")["added_engines"][-1]
        self.assertEqual((wave["questions"], wave["skipped"]), ("headline", ["p02"]))

    def test_yes_refuses_over_the_cap(self):
        os.environ["GEOLAB_CALL_CAP"] = "10"
        with self.assertRaises(RuntimeError):
            pipeline.add_engine(self.store, self.mid, "mock-b", yes=True, log=lambda m: None)
        self.assertFalse(any(a.get("engine") == "mock-b" for a in self.store.iter_answers(self.mid)))


if __name__ == "__main__":
    unittest.main()
