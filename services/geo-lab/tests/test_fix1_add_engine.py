"""FIX1 points 1 and 2 (14.12, after EXPERT_GEO_R2 B1, B2). Always on a copy of the SAII measurement in a temp data
root, with runs.jsonl replaced by a temp file; nothing calls a model.

1. A refused or stopped third-engine wave leaves the measurement intact: one-line refusal, no traceback, no
   not_finished placeholders, plan.json and the (absent) queue.json as before; `report` works afterwards.
   Before FIX1: `add-engine --engine xai --yes` under GEOLAB_NO_LIVE=1 raised LiveDisabled (traceback) and left
   64 a-xai-*.json with status not_finished; `report` then refused and suggested `geolab run <mid>`.
2. Repeating the documented add-engine line does not change the sample. Before FIX1 the second run counted
   "повторов 3" (pipeline: base_reps = max rep over the queue, and SAII has rep-3 stability answers)."""
import contextlib
import io
import os
import shutil
import tempfile
import threading
import unittest
from pathlib import Path

os.environ["GEOLAB_NO_LIVE"] = "1"

from geolab import pipeline  # noqa: E402
from geolab.cli import main as cli_main  # noqa: E402
from geolab.engines.base import LiveDisabled, make_result  # noqa: E402
from geolab.store import Store  # noqa: E402

DATA = Path(__file__).resolve().parents[1] / "data"
SAII = "m-saii-at-20261212-200050"
ENV_KEYS = ("GEOLAB_RUNS", "GEOLAB_CALL_CAP", "GEOLAB_DATA", "GEOLAB_NO_LIVE", "GEOLAB_ALLOW_XAI", "XAI_API_KEY")


def snapshot(mdir: Path) -> dict:
    return {str(p.relative_to(mdir)): p.read_bytes() for p in sorted(mdir.rglob("*")) if p.is_file()
            and p.name != "operator_log.jsonl"}


class FlakyEngine:
    """Answers the first `ok` calls, then raises LiveDisabled (as the xAI adapter does without a key)."""

    def __init__(self, name="mock-x", ok=0):
        self.name, self.ok, self.n, self.lock = name, ok, 0, threading.Lock()

    def ask(self, text, **ctx):
        with self.lock:
            self.n += 1
            n = self.n
        if n > self.ok:
            raise LiveDisabled(f"{self.name}: live calls disabled (test)")
        return make_result(self.name, "m", text, "Some clubs: SAII and others.")


@unittest.skipUnless((DATA / "measurements" / SAII).exists(), "saved measurements not present")
class Fix1Base(unittest.TestCase):
    def setUp(self):
        self._saved = {k: os.environ.get(k) for k in ENV_KEYS}
        self._tmp = tempfile.mkdtemp(prefix="geolab-fix1-")
        runs = os.path.join(self._tmp, "runs.jsonl")
        with open(runs, "w") as fh:
            fh.write("{}\n" * 416)
        os.environ["GEOLAB_RUNS"] = runs
        os.environ["GEOLAB_NO_LIVE"] = "1"
        for k in ("GEOLAB_CALL_CAP", "GEOLAB_ALLOW_XAI", "XAI_API_KEY"):
            os.environ.pop(k, None)
        root = Path(self._tmp) / "data"
        (root / "measurements").mkdir(parents=True)
        shutil.copytree(DATA / "measurements" / SAII, root / "measurements" / SAII)
        os.environ["GEOLAB_DATA"] = str(root)
        self.store = Store(root)
        self.mdir = root / "measurements" / SAII
        self.before = snapshot(self.mdir)

    def tearDown(self):
        for k, v in self._saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        shutil.rmtree(self._tmp, ignore_errors=True)

    def cli(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            rc = cli_main(list(argv))
        return rc, out.getvalue(), err.getvalue()

    def assert_intact(self):
        self.assertEqual(sorted(snapshot(self.mdir)), sorted(self.before))
        self.assertEqual(snapshot(self.mdir), self.before)
        self.assertFalse(list((self.mdir / "answers").glob("a-xai-*")))


class TestRefusedWave(Fix1Base):
    def test_no_live_refuses_in_one_line_and_writes_nothing(self):
        rc, out, err = self.cli("add-engine", SAII, "--engine", "xai", "--yes")
        self.assertEqual(rc, 7)
        self.assertNotIn("Traceback", err)
        refusal = [ln for ln in err.splitlines() if ln.strip()]
        self.assertEqual(len(refusal), 1, err)
        self.assertIn("ничего не записано", refusal[0])
        self.assert_intact()

    def test_missing_key_and_switch_refuse_without_no_live(self):
        os.environ.pop("GEOLAB_NO_LIVE", None)  # preflight refuses before any adapter is built
        rc, _, err = self.cli("add-engine", SAII, "--engine", "xai", "--yes")
        self.assertEqual(rc, 7)
        self.assertIn("GEOLAB_ALLOW_XAI", err)
        os.environ["GEOLAB_ALLOW_XAI"] = "1"
        rc, _, err = self.cli("add-engine", SAII, "--engine", "xai", "--yes")
        self.assertEqual(rc, 7)
        self.assertIn("XAI_API_KEY", err)
        self.assertNotIn("Traceback", err)
        self.assert_intact()

    def test_engine_that_fails_at_once_restores_everything(self):
        with self.assertRaises(pipeline.AddEngineRefused) as cm:
            pipeline.add_engine(self.store, SAII, "mock-x", yes=True, engine_objects=[FlakyEngine(ok=0)],
                                log=lambda m: None)
        self.assertIn("nothing kept", str(cm.exception))
        self.assert_intact()
        self.assertFalse((self.mdir / "queue.json").exists())

    def test_engine_that_stops_midwave_keeps_answers_and_report_works(self):
        with self.assertRaises(pipeline.AddEngineRefused) as cm:
            pipeline.add_engine(self.store, SAII, "mock-x", yes=True, engine_objects=[FlakyEngine(ok=2)],
                                log=lambda m: None)
        self.assertIn("2 answers of mock-x were received and kept", str(cm.exception))
        statuses = [a.get("status") for a in self.store.iter_answers(SAII) if a.get("engine") == "mock-x"]
        self.assertEqual(statuses, ["answered", "answered"])
        q = self.store.read_json(SAII, "queue")
        self.assertEqual(q["counts"]["not_finished"], 0)
        # report (no model) works on the stopped wave
        rc, out, err = self.cli("report", SAII, "--reuse-model-work")
        self.assertEqual(rc, 0, err)
        # the same command resumes: the remaining 62 attempts with the stored reps
        info = pipeline.add_engine(self.store, SAII, "mock-x")
        self.assertEqual((info["reps"], info["calls_to_make"]), (2, 62))

    def test_report_after_an_interrupted_wave_suggests_a_command_that_works(self):
        q = {"measurement_id": SAII, "added_engines": [{"engine": "xai", "reps": 2, "questions": "headline"}],
             "items": [{"attempt_id": "a-xai-p01-r1", "prompt_id": "p01", "engine": "xai", "rep": 1, "set": "base",
                        "status": "not_finished"}], "counts": {"not_finished": 1}}
        self.store.write_json(SAII, "queue", q)
        rc, out, err = self.cli("report", SAII, "--reuse-model-work")
        self.assertEqual(rc, 6)
        self.assertIn(f"add-engine {SAII} --engine xai --yes", out + err)
        self.assertNotIn("geolab run", out + err)


class TestRepeatKeepsReps(Fix1Base):
    def test_second_run_is_a_noop_with_the_same_reps(self):
        info = pipeline.add_engine(self.store, SAII, "mock-b", yes=True, log=lambda m: None)
        self.assertEqual((info["reps"], info["attempts"]), (2, 64))
        plan = self.store.read_json(SAII, "plan")
        self.assertEqual(plan["base_reps"], 2)
        again = pipeline.add_engine(self.store, SAII, "mock-b")
        self.assertEqual((again["reps"], again["attempts"], again["calls_to_make"]), (2, 64, 0))
        rc, out, _ = self.cli("add-engine", SAII, "--engine", "mock-b", "--yes")
        self.assertEqual(rc, 0)
        self.assertIn("повторов 2", out)
        self.assertIn("уже завершены", out)
        self.assertEqual(sum(1 for a in self.store.iter_answers(SAII) if a.get("engine") == "mock-b"), 64)

    def test_other_reps_on_a_started_wave_is_refused(self):
        pipeline.add_engine(self.store, SAII, "mock-b", yes=True, log=lambda m: None)
        with self.assertRaises(pipeline.AddEngineRefused):
            pipeline.add_engine(self.store, SAII, "mock-b", reps=3)
        rc, _, err = self.cli("add-engine", SAII, "--engine", "mock-b", "--reps", "3", "--yes")
        self.assertEqual(rc, 7)
        self.assertNotIn("Traceback", err)


if __name__ == "__main__":
    unittest.main()
